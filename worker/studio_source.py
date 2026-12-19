"""Bounded local transport for Studio. Only public lnovel books, no library paths."""

import contextlib
import functools
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import shutil
import socket
import select
import socketserver
import stat
import struct
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler

import novel
from archive import Review, space, verify

log = logging.getLogger(__name__)
CACHE = Path("/cache/studio-lnovel")
MAX_EPUB = 128 << 20
slot = threading.BoundedSemaphore(1)


@functools.lru_cache(maxsize=64)
def _search(query, window):
    try:
        rows = novel._results("lnovel", query)
    except RuntimeError as error:
        if str(error) == "lnovel.org HTTP 404":
            return []
        raise
    return [
        dict(id=str(r["book_id"]), title=r["title"], author=r.get("author") or "")
        for r in rows
        if novel._norm(query) in novel._norm(novel.bili_index.simplified(r["title"]))
        and re.fullmatch(r"[1-9]\d{0,14}", str(r["book_id"]), re.ASCII)
    ]


@functools.lru_cache(maxsize=12)
def _book(book, window):
    return novel.inspect_source({"url": "https://lnovel.org/books-" + book}, CACHE)


def signature(info):
    return hashlib.sha256(
        json.dumps(
            [
                info["sourceId"],
                info["title"],
                info["author"],
                [
                    (
                        v["volume"],
                        v["title"],
                        [(c["key"], c["title"]) for c in v["items"]],
                    )
                    for v in info["chapters"]
                ],
            ],
            ensure_ascii=False,
        ).encode()
    ).hexdigest()


def catalog(info):
    return dict(
        novel=dict(
            id=info["sourceId"],
            title=info["title"],
            author=info["author"],
            url=info["url"],
            status=info["status"],
            description=info["description"],
            tags=info["tags"],
            sourceId="lnovel",
        ),
        revision=signature(info),
        volumes=[
            dict(
                index=int(v["volume"]),
                name=v["title"],
                chapters=[dict(name=c["title"], url=c["url"]) for c in v["items"]],
                chapterCount=len(v["items"]),
            )
            for v in info["chapters"]
        ],
    )


@contextlib.contextmanager
def export(info, payload, cancelled=None):
    volumes = payload.get("volumes")
    if (
        not isinstance(volumes, list)
        or not 1 <= len(volumes) <= 50
        or any(
            not isinstance(v, str) or not re.fullmatch("[1-9][0-9]{0,3}", v)
            for v in volumes
        )
        or len(set(volumes)) != len(volumes)
        or signature(info) != payload.get("revision")
    ):
        raise Review("目录有变动或卷号无效，请重新选择")
    selected = [v for v in info["chapters"] if v["volume"] in volumes]
    if (
        [v["volume"] for v in selected] != volumes
        or any(g["volume"] in volumes for g in info["gaps"])
        or any(v.get("lockedCount") or not v["items"] for v in selected)
    ):
        raise Review("所选分卷缺章或不可用")
    items = [c for v in selected for c in v["items"]]
    if len(items) > 600:
        raise Review("单次合卷超过 600 章，请分批下载")
    directory = CACHE / novel._digest(info["url"])
    directory.mkdir(parents=True, exist_ok=True)
    space(directory)
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        path = Path(tmp) / "book.epub"
        entry = dict(selected[0])
        if len(selected) > 1:
            entry.update(
                title=selected[0]["title"] + " 至 " + selected[-1]["title"],
                key=novel._digest(",".join(v["key"] for v in selected)),
                items=items,
            )
        novel._export(
            info,
            entry,
            directory,
            path,
            "epub",
            add_title=payload.get("addTitle") is True,
            cancelled=cancelled,
        )
        if path.stat().st_size > MAX_EPUB:
            raise Review("EPUB 过大，请分卷下载")
        verify(path)
        yield path


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, data, code=200):
        raw = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self):
        self.connection.settimeout(25)
        try:
            n = int(self.headers.get("Content-Length", 0))
            if not 0 < n <= 4096:
                raise Review("请求超出上限")
            p = json.loads(self.rfile.read(n))
            if not isinstance(p, dict):
                raise Review("无效请求")
            if self.path == "/search":
                q = p.get("query")
                if not isinstance(q, str) or len(q) > 100 or not novel._norm(q):
                    raise Review("无效书名")
                return self.reply(
                    _search(novel.bili_index.simplified(q), int(time.time() / 600))
                )
            book = p.get("book")
            if (
                self.path not in ("/catalog", "/epub")
                or not isinstance(book, str)
                or not re.fullmatch("[1-9][0-9]{0,14}", book)
            ):
                raise Review("无效书号")
            CACHE.mkdir(parents=True, exist_ok=True)
            info = _book(book, int(time.time() / 180))
            if self.path == "/catalog":
                return self.reply(catalog(info))
            if not slot.acquire(False):
                return self.reply({"error": "已有百科下载任务，请稍后重试"}, 429)
            try:

                def cancelled():
                    return bool(
                        select.select([self.connection], [], [], 0)[0]
                    ) and not self.connection.recv(1, socket.MSG_PEEK)

                with export(info, p, cancelled) as path, path.open("rb") as fp:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/epub+zip")
                    self.send_header("Content-Length", str(path.stat().st_size))
                    self.send_header(
                        "X-Sha256", hashlib.file_digest(fp, "sha256").hexdigest()
                    )
                    self.end_headers()
                    fp.seek(0)
                    shutil.copyfileobj(fp, self.wfile)
            finally:
                slot.release()
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            return
        except Review as exc:
            self.reply({"error": str(exc)[:140]}, 409)
        except Exception as exc:
            log.warning("Studio lnovel %s: %s", self.path, type(exc).__name__)
            self.reply({"error": "百科暂不可用，请稍后重试"}, 503)


class Local(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True
    capacity = threading.BoundedSemaphore(5)

    def verify_request(self, request, client_address):
        _, uid, _ = struct.unpack(
            "3i", request.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
        )
        return uid == os.getuid() and self.capacity.acquire(False)

    def process_request_thread(self, *args):
        try:
            super().process_request_thread(*args)
        finally:
            self.capacity.release()


def start(directory):
    root = Path(directory)
    st = root.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise Review("Studio 共享目录须由当前账号持有，权限 0700")
    file = root / "lnovel.sock"
    if file.exists():
        if not stat.S_ISSOCK(file.lstat().st_mode):
            raise Review("套接字路径已被占用")
        file.unlink()
    server = Local(str(file), Handler)
    file.chmod(0o600)
    threading.Thread(
        target=server.serve_forever, name="studio-lnovel", daemon=True
    ).start()
    return server
