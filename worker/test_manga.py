"""Offline: check Library requests and consumption of per-batch fixtures."""

import io
import json
import os
import tempfile
import threading
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import manga
import yaml
from archive import Review, verify
from PIL import Image

URL = "https://manhua.zaimanhua.com/details/123"
SPEC = {
    "url": URL,
    "title": "样书",
    "kind": "manga",
    "subjectId": "42",
    "engine": "manga",
}


def listing(*numbers):
    return {
        "title": SPEC["title"],
        "grabber": "Zaimanhua",
        "chapters": [
            {"number": n, "title": f"第{n}话", "id": str(i + 1), "volume": 2}
            for i, n in enumerate(numbers)
        ],
    }


def sample_cbz(path):
    img = io.BytesIO()
    Image.new("RGB", (16, 16), "yellow").save(img, format="PNG")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("000.png", img.getvalue())


class MangaTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache = Path(tmp.name)
        self.source = listing(1, 2, 2.5, 4)
        self.batches = []
        self.missing = set()
        self.code = 0
        self.extra = False
        self.site_title = "样书"
        self.policy = self.enterContext(patch.object(manga._access, "allowed"))
        self.enterContext(patch.dict(os.environ, MIN_FREE_MIB="0"))
        self.run_cli = self.enterContext(
            patch.object(manga, "_run", side_effect=self.cli)
        )

    def cli(self, root, *args, timeout):
        if args[0] == "list":
            self.assertEqual(args, ("list", "--json", URL))
            return 0, json.dumps(self.source).encode()
        self.assertEqual(args, ("library", "series.yaml"))
        config = yaml.safe_load((root / args[1]).read_text())
        (entry,) = config["series"]
        self.assertEqual(entry["url"], URL)
        keys = entry["chapters"].split(",")
        self.batches.append(keys)
        out = root / config["defaults"]["output-dir"]
        self.assertEqual(out.resolve().parent, root)
        self.assertEqual(config["defaults"]["series-folder"], False)
        for key in keys:
            if key not in self.missing:
                sample_cbz(out / f"ch-{key}.cbz")
        if self.extra:
            sample_cbz(out / f"ch-{keys[0]} v2.cbz")
        stat = {"siteTitle": self.site_title, "result": "failed" if self.code else "ok"}
        tmp = root / ".cache.tmp"
        tmp.write_text(json.dumps({"version": 1, "series": {URL: {"": stat}}}))
        tmp.replace(root / "series.cache.json")
        return self.code, b""

    def test_links_and_scope(self):
        self.assertEqual(
            manga.validate_url("http://zaimanhua.com/detail/123/标题/"), URL
        )
        self.assertEqual(
            manga.validate_url("https://www.zaimanhua.com/details2/123"), URL
        )
        self.assertEqual(
            manga.validate_url("http://guya.moe/read/manga/Test"),
            "https://guya.cubari.moe/read/manga/Test/",
        )
        for url in (
            "file:///tmp",
            "http://localhost/",
            "https://jjmhw.cc.evil/book/123",
            "https://evil@jjmhw.cc/book/3",
            "https://jjmhw.cc:444/book/1",
            "https://baozimh.org/manga/sample",
            "https://jjmhw.cc/chapter/1",
            "https://danke.moe/read/manga/T/1/",
            URL + "?q=1",
            URL + "\n",
            URL + "/../",
        ):
            with self.subTest(url=url), self.assertRaises(Review):
                manga.validate_url(url)

    def test_manual_review(self):
        self.source = listing(1, 2, 2, 3, 3.25, 4, 7)
        self.source["chapters"][3]["locked"] = True
        self.source["chapters"][-1]["unnumbered"] = True
        info = manga.inspect_source(SPEC, self.cache)
        self.assertEqual(info["ambiguous"], ["2", "3.25"])
        self.assertEqual(info["locked"], ["3"])
        self.assertEqual(info["unnumbered"], 1)
        for key in ["2", "3", "3.25", "7", "1,2", "1-"]:
            with self.subTest(key=key), self.assertRaises(Review):
                list(manga.collect(SPEC, self.cache, set(), key, catalog=info))
        self.assertFalse(self.batches)

    def test_locked_series_waits_for_unlock(self):
        self.source = listing(1)
        self.source["chapters"][0]["locked"] = True
        self.assertEqual(list(manga.collect(SPEC, self.cache, set())), [])
        self.assertFalse(self.batches)

    def test_single(self):
        for item in manga.collect(SPEC, self.cache, set(), "002.50"):
            self.assertEqual(item["key"], "2.5")
            self.assertEqual(item["volume"], "2")
            self.assertEqual(verify(item["path"])["images"], 1)
        self.assertEqual(self.batches, [["2.5"]])
        self.assertFalse(list(self.cache.rglob("*.cbz")))

    def test_incremental_and_gap(self):
        info = manga.inspect_source(SPEC, self.cache)
        self.assertEqual(info["gaps"], ["3"])
        keys = [
            row["key"]
            for row in manga.collect(SPEC, self.cache, {"1", "4"}, catalog=info)
        ]
        self.assertEqual(keys, ["2", "2.5"])
        self.assertEqual(self.run_cli.call_count, 2)
        self.assertEqual(self.batches, [["2", "2.5"]])
        self.assertFalse(list(manga.collect(SPEC, self.cache, {"1", "2", "2.5", "4"})))
        self.assertEqual(len(self.batches), 1)

    def test_partial_success_and_resume(self):
        self.missing, self.code = {"2"}, 1
        done = set()
        with self.assertRaisesRegex(RuntimeError, "未产出 2"):
            for item in manga.collect(SPEC, self.cache, done):
                done.add(item["key"])
        self.assertEqual(done, {"1", "2.5", "4"})
        self.missing, self.code = set(), 0
        self.assertEqual(
            [r["key"] for r in manga.collect(SPEC, self.cache, done)], ["2"]
        )
        self.assertEqual(self.batches[-1], ["2"])

    def test_empty_success_not_accepted(self):
        self.missing = {"1"}
        with self.assertRaises(RuntimeError):
            list(manga.collect(SPEC, self.cache, set(), "1"))

    def test_duplicate_output_and_title_change(self):
        self.extra = True
        with self.assertRaisesRegex(Review, "多版本"):
            list(manga.collect(SPEC, self.cache, set(), "1"))
        self.extra = False
        self.site_title = "异版"
        with self.assertRaisesRegex(Review, "标题"):
            list(manga.collect(SPEC, self.cache, set(), "1"))

    def test_policy_denial(self):
        self.policy.side_effect = PermissionError("robots")
        with self.assertRaisesRegex(Review, "robots"):
            list(manga.collect(SPEC, self.cache, set()))
        self.run_cli.assert_not_called()

    def test_guardrails(self):
        with patch.object(manga, "space", side_effect=OSError("空间不足")):
            with self.assertRaises(OSError):
                list(manga.collect(SPEC, self.cache, set()))
        self.assertEqual(len(self.batches), 0)
        self.run_cli.side_effect = lambda *args, **kwargs: (3, b"")
        with self.assertRaisesRegex(RuntimeError, "退出码 3"):
            manga.inspect_source(SPEC, self.cache)


@unittest.skipUnless(os.environ.get("MANGA_BIN"), "optional real v28.2.0 binary")
class ParserTests(unittest.TestCase):
    @unittest.skipUnless(
        os.environ.get("MANGA_TEST_LOCAL") == "1", "optional local HTTP fixture"
    )
    def test_real_library_cbz(self):
        # Local generated pages exercise the unmodified Go CLI, without configuring a real subscription.
        buf = io.BytesIO()
        Image.new("RGB", (680, 1080), "blue").save(buf, "PNG")
        requests = []

        class Site(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                requests.append(self.path)
                routes = {
                    "/book/1": (
                        b'<html><h1>Fixture</h1><ul id="detail-list-select">'
                        b'<li><a href="/chapter/22">Chapter 2</a></li>'
                        b'<li><a href="/chapter/11">Chapter 1</a></li></ul></html>'
                    ),
                    "/chapter/11": b'<div class="comiclist"><img class="lazy" data-src="/p.png"></div>',
                    "/p.png": buf.getvalue(),
                }
                data = routes.get(self.path, b"")
                self.send_response(200 if data else 404)
                self.send_header(
                    "Content-Type",
                    "image/png" if self.path == "/p.png" else "text/html",
                )
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        with (
            tempfile.TemporaryDirectory() as tmp,
            ThreadingHTTPServer(("127.0.0.1", 0), Site) as server,
        ):
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                root = Path(tmp)
                url = f"http://127.0.0.1:{server.server_port}/book/1"
                code, output = manga._run(root, "list", "--json", url, timeout=15)
                self.assertEqual(code, 0)
                doc = json.loads(output)
                self.assertEqual([row["number"] for row in doc["chapters"]], [1, 2])
                catalog = dict(url=url, title=doc["title"])
                for _ in range(2):
                    keys = []
                    for item in manga._batch(root, catalog, [{"key": "1"}]):
                        keys.append(item["key"])
                        self.assertEqual(verify(item["path"])["images"], 1)
                    self.assertEqual(keys, ["1"])
                self.assertNotIn("/chapter/22", requests)
            finally:
                server.shutdown()
                thread.join()

    def test_library_schema_offline(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manga._write_series(root, URL, ["1", "2.5"], root / "incoming")
            code, result = manga._run(
                root, "library", "status", "series.yaml", timeout=10
            )
            self.assertEqual(code, 0)
            self.assertIn(b"chapters 1,2.5", result)


if __name__ == "__main__":
    unittest.main()
