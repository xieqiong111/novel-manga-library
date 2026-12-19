"""Isolated Worker + real DSH tools. Network fixtures serve on loopback only."""

import os
import secrets
import subprocess
import sys
import tempfile
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "worker"))
from ledger import Library
from service import Handler
from test_novel import LIN, chapter, info, png


def page(url):
    if url == LIN or url == LIN.replace("23.html", "24.html"):
        return info().replace("/book/23/", "/book/24/") if "24.html" in url else info()
    for i in (1, 2):
        if url.endswith(f"/23/{i}.html"):
            return chapter(i)
    raise AssertionError("Unexpected fixture request")


def main():
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp).resolve()
        for folder in (
            "state",
            "cache",
            "media/manga",
            "media/novel",
            "settings",
            "config",
        ):
            (base / folder).mkdir(parents=True)
        token = base / "jobs.token"
        token.write_text("studio_jobs_" + secrets.token_urlsafe(32))
        os.environ.update(TOKEN_FILE=str(token), MIN_FREE_MIB="0")
        library = Library(
            *(base / k for k in ("state", "cache", "media", "settings", "config"))
        )
        stop = threading.Event()

        def consume():
            while not stop.wait(0.05):
                library.tick()

        with (
            patch("novel._allowed", return_value=4),
            patch("novel._get", side_effect=png),
            patch("novel._page", side_effect=page),
            ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server,
        ):
            server.library = library
            server.capacity = threading.BoundedSemaphore(1)
            scheduler = threading.Thread(target=consume)
            http = threading.Thread(target=server.serve_forever)
            scheduler.start()
            http.start()
            try:
                env = {k: os.environ[k] for k in ("PATH", "LANG") if k in os.environ}
                env.update(
                    HOME=tmp,
                    LN_STUDIO_JOB_TOKEN_FILE=str(token),
                    LN_STUDIO_TASK_MODE="managed",
                    LN_WORKER_URL=f"http://127.0.0.1:{server.server_port}",
                )
                subprocess.run(
                    ["node", "scripts/verify-worker-flow.mjs"],
                    cwd=ROOT,
                    env=env,
                    check=True,
                    timeout=30,
                )
                books = list((base / "media").rglob("*.epub"))
                assert len(books) == 1 and books[0].parent.name == "星星"
                print("PASS one verified EPUB, no extra edition", books[0].name)
            finally:
                stop.set()
                server.shutdown()
                scheduler.join()
                http.join()


if __name__ == "__main__":
    main()
