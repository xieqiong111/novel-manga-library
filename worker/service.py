"""Private Docker-network endpoint, bounded queue consumer and liveness probe."""

import fcntl
import hmac
import json
import logging
import os
import signal
import sqlite3
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from archive import Review
from ledger import Library, detail, encode


def credential():
    value = Path(os.getenv("TOKEN_FILE", "/run/worker.token")).read_text().strip()
    if not 32 <= len(value) <= 258:
        raise RuntimeError("无效的任务密钥")
    return ("Bearer " + value).encode()


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(15)
        super().setup()

    def log_message(self, *args):
        pass

    def reply(self, status, result):
        data = encode(result).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path != "/health":
            return self.reply(404, {})
        ok = (
            self.server.consumer.is_alive()
            and time.monotonic() - self.server.pulse < 7500
        )
        self.reply(200 if ok else 503, dict(ok=ok))

    def do_POST(self):
        try:
            if not hmac.compare_digest(
                self.headers.get("Authorization", "").encode(), credential()
            ):
                return self.reply(401, dict(error="未授权", code="AUTH"))
            name = self.path.removeprefix("/v1/")
            if not self.path.startswith("/v1/") or "/" in name:
                return self.reply(404, {})
            size = int(self.headers.get("Content-Length", "0"))
            if (
                not 0 < size <= 32768
                or self.headers.get_content_type() != "application/json"
            ):
                return self.reply(400, dict(error="需要 JSON 请求", code="INPUT"))
            payload = json.loads(self.rfile.read(size))
            if name in ("search_media", "repair_source", "verify_archive"):
                if not self.server.capacity.acquire(blocking=False):
                    return self.reply(
                        429, dict(error="已有查询正在执行，请稍后重试", code="BUSY")
                    )
                try:
                    result = self.server.library.call(name, payload)
                finally:
                    self.server.capacity.release()
            else:
                result = self.server.library.call(name, payload)
            self.reply(200, result)
        except (Review, sqlite3.IntegrityError) as exc:
            self.reply(409, dict(error=detail(exc), code="REVIEW"))
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            self.reply(400, dict(error=detail(exc), code="INPUT"))
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as exc:
            logging.warning("request failure %s", detail(exc))
            self.reply(503, dict(error=detail(exc), code="UNAVAILABLE"))


def serve(library, bind=("0.0.0.0", 8731)):
    credential()
    server = ThreadingHTTPServer(bind, Handler)
    server.library = library
    library.heartbeat = lambda: setattr(server, "pulse", time.monotonic())
    server.capacity = threading.BoundedSemaphore(1)
    server.timeout = 1
    server.pulse = time.monotonic()
    stop = threading.Event()

    def consume():
        while not stop.is_set():
            server.pulse = time.monotonic()
            if not library.tick():
                stop.wait(3)

    server.consumer = threading.Thread(target=consume, daemon=True)
    server.consumer.start()
    local = None
    if os.getenv("STUDIO_LNOVEL") == "1":
        import studio_source
        local = studio_source.start(os.environ["BILI_INDEX_DIR"])
    if os.getenv("BILI_INDEX_DIR"):
        import bili_index
        import novel

        threading.Thread(
            target=bili_index.maintain,
            args=(stop, novel._page),
            daemon=True,
            name="bili-index",
        ).start()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    logging.info("library worker ready")
    with server:
        while not stop.is_set():
            server.handle_request()
            if not server.consumer.is_alive() or time.monotonic() - server.pulse > 7500:
                raise RuntimeError("任务进程退出或超时，等待容器恢复")
        if local:
            local.shutdown()
            local.server_close()
        server.consumer.join(25)


if __name__ == "__main__":
    os.umask(0o027)
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )
    with open("/state/service.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        serve(Library("/state", "/cache", "/media", "/studio", "/config"))
