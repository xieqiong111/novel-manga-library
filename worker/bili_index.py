"""Small, atomic title cache. One directory shared with Studio, no book bodies."""

import json
import logging
import os
import re
import tempfile
import threading
import time
from functools import lru_cache
from pathlib import Path
from urllib.parse import urljoin

from archive import Review, space
from lxml import html
from opencc import OpenCC

BASE = "https://www.bilinovel.net"
SEEDS = ("/top/goodnum/1.html", "/", "/wenku/", "/top/monthvisit/1.html")
PAGE = "/wenku/lastupdate_0_0_0_0_0_0_0_{}_0.html"
WINDOW = 90 * 86400
log = logging.getLogger(__name__)
origin = threading.Lock()
_converter = OpenCC("t2s")


@lru_cache(maxsize=16384)
def simplified(text):
    return _converter.convert(text)


def index_file():
    return Path(os.environ.get("BILI_INDEX_DIR", "/cache/bili-index")) / "books-v1.json"


def read():
    path = index_file()
    try:
        if path.stat().st_size > 16 << 20:
            raise Review("书名索引超出限制")
        obj = json.loads(path.read_bytes())
    except FileNotFoundError:
        return {"version": 1, "books": {}, "last": {}, "cursor": 2}
    if obj.get("version") != 1 or not isinstance(obj.get("books"), dict):
        raise Review("不兼容的哔哩轻小说索引")
    return obj


def rows(raw):
    doc = html.fromstring(raw)
    if "哔哩轻小说" not in (doc.findtext(".//title") or ""):
        raise Review("书目页标题异常")
    result = {}
    for node in doc.xpath('//a[starts-with(@href,"/novel/")]'):
        m = re.fullmatch(r"/novel/([1-9][0-9]{0,14})\.html", node.get("href"))
        if not m:
            continue
        title = (
            node.xpath(
                'string(.//*[contains(concat(" ", normalize-space(@class), " "), " book-title ")])'
            )
            or node.xpath("string(.//img/@alt)")
        ).strip()
        if not 1 <= len(title) <= 200:
            continue
        author = "".join(
            node.xpath('.//*[contains(@class,"book-author")]/text()')
        ).strip()
        src = node.xpath("string(.//img/@data-src)") or node.xpath(
            "string(.//img/@src)"
        )
        cover = urljoin(BASE, src) if src else ""
        if not cover.startswith(BASE + "/files/article/image/") or "\\" in cover:
            cover = ""
        if m[1] not in result or author:
            result[m[1]] = dict(
                book_id=m[1], title=title, author=author[:100], cover_url=cover
            )
    if len(result) < 5:
        raise Review("书目页未返回足够的作品卡片")
    pages = [
        int(m[1])
        for href in doc.xpath("//a/@href")
        if (
            m := re.fullmatch(
                r"/wenku/lastupdate_0_0_0_0_0_0_0_([0-9]{1,3})_0\.html", href
            )
        )
    ]
    return result, min(max(pages, default=1), 300)


def refresh(page, now=None):
    """Run from one writer only. Renew the shelves, then walk the published pager slowly."""
    now = int(time.time() if now is None else now)
    obj = read()
    path = next((p for p in SEEDS if now - obj["last"].get(p, 0) >= 43200), None)
    if not path:
        if obj["cursor"] > obj.get("end", 1) or now - obj.get("advanced", 0) < 900:
            return False
        path = PAGE.format(obj["cursor"])
    if not origin.acquire(blocking=False):
        return False
    try:
        result, end = rows(page(BASE + path))
    finally:
        origin.release()
    if path in SEEDS:
        obj["last"][path] = now
        if path == "/wenku/" and end > 1:
            obj["end"] = end
            if obj["cursor"] > end and now - obj.get("advanced", 0) > 7 * 86400:
                obj["cursor"] = 2
    else:
        obj["cursor"] += 1
        obj["advanced"] = now
    for bid, row in result.items():
        prev = obj["books"].get(bid, {})
        if prev.get("title") == row["title"]:
            for k in ("author", "cover_url"):
                row[k] = row[k] or prev.get(k, "")
        obj["books"][bid] = dict(row, seen=now)
    obj["books"] = {k: v for k, v in obj["books"].items() if now - v["seen"] <= WINDOW}
    obj["updated"] = now
    target = index_file()
    target.parent.mkdir(parents=True, exist_ok=True)
    space(target.parent, 32 << 20)
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf8", dir=target.parent, delete=False
    ) as fp:
        tmp = Path(fp.name)
        try:
            json.dump(obj, fp, ensure_ascii=False, separators=(",", ":"))
            fp.flush()
            os.fsync(fp.fileno())
            if fp.tell() > 16 << 20:
                raise Review("索引超过上限")
            tmp.replace(target)
        finally:
            tmp.unlink(missing_ok=True)
    log.info("Bili index: %d titles, cursor %d", len(obj["books"]), obj["cursor"])
    return True


def maintain(stop, page):
    while not stop.is_set():
        try:
            wait = 12 if refresh(page) else 120
        except Exception as exc:
            log.warning("Bili index retained (%s)", type(exc).__name__)
            wait = 1800
        stop.wait(wait)


def lookup():
    obj = read()
    now = time.time()
    data = [v for v in obj["books"].values() if now - v["seen"] <= WINDOW]
    return data, dict(
        mode="public_index",
        indexed=len(data),
        updated=obj.get("updated"),
        state=(
            "warming" if not data else "stale" if now - obj["updated"] > 86400 else "ok"
        ),
        count=0,
    )
