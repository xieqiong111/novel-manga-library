"""Public catalog, partial volume and source degradation regressions."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import ledger
import novel
import novel_sources
from archive import Review, verify
from novel_policy import PublicAccess
from test_novel import SF, png

BOOK = "https://www.17k.com/book/42.html"
DETAIL = """<div class="Info "><h1><a href="/list/42.html">星旅</a></h1>
<div id="bookCover"><img src="http://static.17k.com/book/42.jpg"></div></div>"""
CATALOG = """<h1 class="Title">星旅</h1><div class="Author"><a>作者</a></div>
<dl class="Volume"><dt><span class="tit">正文</span></dt>
<dd><a href="/chapter/42/91.html"><span>第一幕</span></a></dd></dl>"""
BODY = (
    """<div id="readArea"><h1>第一幕</h1><div class="p"><p>公开正文</p></div></div>"""
)
LIST = """<title>轻小说_17K</title><table><tr><td class="td3"><a href="//www.17k.com/book/42.html">星旅</a></td>
<td><li class="zz"><a>作者</a></li><dt><img src="http://static.17k.com/book/42.jpg"></dt></td></tr></table>"""
SFINFO = '<span class="book_newtitle">星旅</span>'
SFINDEX = """<div class="mulu">序言</div><div><ul class="mulu_list"></ul></div>
<div class="mulu">正文</div><div><ul class="mulu_list">
<a href="/c/1/"><li>第一幕</li></a>
<a href="/c/2/"><li><span>第二幕</span><span class="icon-lock2"></span></li></a>
</ul></div>"""
SFBODY = '<div class="yuedu Content_Frame"><div><p>公开正文</p></div></div>'


class SourceTests(unittest.TestCase):
    def setUp(self):
        self.cache = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, MIN_FREE_MIB="0"))
        self.enterContext(patch.dict(novel_sources._cache, clear=True))

    def test_public_links(self):
        self.assertEqual(novel.validate_url("http://book.sfacg.com/Novel/45/"), SF)
        self.assertEqual(novel.validate_url("https://www.17k.com/list/42.html"), BOOK)
        for invalid in [
            BOOK + "?token=x",
            BOOK.replace("17k.com", "17k.com.evil"),
            BOOK.replace("/book/", "/chapter/"),
        ]:
            with self.assertRaises(Review):
                novel.validate_url(invalid)

    def test_listing_cache_and_status(self):
        def page(url):
            if "lnovel.org" in url:
                return "<title>轻小说百科</title><main></main>"
            if "linovel" in url:
                raise PermissionError("restricted")
            if "sfacg" in url:
                return '{"Novels":[]}'
            self.assertIn(url, novel_sources.LISTINGS)
            return LIST

        with patch("novel._page", side_effect=page) as calls:
            result = novel.search_report("星旅")
            self.assertEqual(result["sources"]["linovel"]["state"], "restricted")
            self.assertEqual(result["sources"]["17k"]["indexed"], 1)
            self.assertEqual(result["sources"]["17k"]["count"], 1)
            self.assertEqual(result["results"][0]["url"], BOOK)
            self.assertEqual(result["results"][0]["author"], "作者")
            self.assertEqual(novel.search("无关"), [])
            self.assertEqual(calls.call_count, 8)
        with patch("novel._page", side_effect=RuntimeError("bad")):
            novel_sources._cache.clear()
            self.assertFalse(novel.search_report("星旅")["searchAvailable"])
            with self.assertRaises(RuntimeError):
                novel.search("星旅")

    def test_17k_exports(self):
        with (
            patch("novel._page", side_effect=[DETAIL, CATALOG, BODY]) as page,
            patch("novel._allowed", return_value=4),
            patch("novel._get", side_effect=png) as get,
        ):
            s = {"url": BOOK}
            meta = novel.inspect_source(s, self.cache)
            self.assertTrue(meta["catalogComplete"])
            self.assertEqual(meta["title"], "星旅")
            self.assertEqual(meta["author"], "作者")
            for fmt in ["txt", "epub"]:
                iterator = novel.collect(
                    dict(s, format=fmt), self.cache, set(), catalog=meta
                )
                path = next(iterator)["path"]
                self.assertEqual(verify(path)["images"], int(fmt == "epub"))
                iterator.close()
            self.assertEqual(
                get.call_args.args[0], "https://static.17k.com/book/42.jpg"
            )
            self.assertEqual(page.call_count, 3)

    def test_bad_catalog_and_paid(self):
        for bad in (
            CATALOG.replace("星旅", "同名异书"),
            CATALOG.replace("/42/", "/43/"),
        ):
            with (
                patch("novel._page", side_effect=[DETAIL, bad]),
                self.assertRaises(Review),
            ):
                novel.inspect_source({"url": BOOK}, self.cache)
        with patch(
            "novel._page",
            side_effect=[DETAIL, CATALOG.replace("<span>", "<span class='vip'>")],
        ) as page:
            meta = novel.inspect_source({"url": BOOK}, self.cache)
            self.assertEqual(meta["candidateCount"], 0)
            self.assertEqual(meta["locked"], [{"volume": "1", "count": 1}])
            with self.assertRaises(Review):
                list(novel.collect({"url": BOOK}, self.cache, set(), catalog=meta))
            self.assertEqual(page.call_count, 2)

    def test_sf_lock_and_empty_keep_volume_numbers(self):
        s = {"url": SF, "format": "txt"}
        with patch("novel._page", side_effect=[SFINFO, SFINDEX, SFBODY]) as page:
            info = novel.inspect_source(s, self.cache)
            self.assertEqual(info["emptyVolumes"], ["1"])
            self.assertEqual(info["candidateCount"], 1)
            self.assertEqual(info["chapterCount"], 2)
            self.assertEqual(info["chapters"][0]["volume"], "2")
            self.assertFalse(info["catalogComplete"])
            for key in (None, "1", "2", "c2"):
                with self.assertRaises(Review):
                    list(novel.collect(s, self.cache, set(), key, catalog=info))
            it = novel.collect(s, self.cache, set(), "c1", catalog=info)
            self.assertIn("公开正文", next(it)["path"].read_text())
            it.close()
            self.assertEqual(page.call_count, 3)

    def test_sf_app_prompt_never_cached_or_published(self):
        item = {"title": "一", "key": "c1", "url": "https://m.sfacg.com/c/1/"}
        for text in [
            '<img src="//rs.sfacg.com/web/novel/images/images/qrcode.png">',
            "请下载 APP 阅读全文",
        ]:
            with (
                patch("novel._page", return_value=SFBODY.replace("公开正文", text)),
                self.assertRaises(Review),
            ):
                novel._download_chapter({"source": "sfacg"}, self.cache, item)
        self.assertFalse(list(self.cache.glob("*.json")))
        path = self.cache / (novel._digest(item["url"] + "\n一") + ".json")
        path.write_text(json.dumps({"content": "请打开客户端查看", "extra": {}}))
        with self.assertRaises(Review):
            novel._download_chapter({"source": "sfacg"}, self.cache, item)

    def test_mixed_sf_worker_single_and_replay(self):
        paths = [
            self.cache / n for n in ("state", "cache", "media", "studio", "config")
        ]
        for folder in paths + [self.cache / "media/manga", self.cache / "media/novel"]:
            folder.mkdir()
        lib = ledger.Library(*paths)
        spec = dict(
            title="星旅",
            url=SF,
            engine="novel",
            kind="novel",
            subjectId="42",
            paused=True,
        )
        sub = lib.call("add_subscription", spec)["subscriptionId"]
        with patch(
            "novel._page", side_effect=[SFINFO, SFINDEX, SFBODY, SFINFO, SFINDEX]
        ):
            for progress in [1, 0]:
                job = lib.call(
                    "download_chapter", dict(subscriptionId=sub, chapter="c1")
                )
                self.assertTrue(lib.tick())
                row = lib.call("get_download_status", job)["jobs"][0]
                self.assertEqual(row["state"], "completed", row["reason"])
                self.assertEqual(row["progress"], progress)
        status = lib.call("get_library_status", {})
        self.assertEqual(status["counts"]["items"], 1)
        self.assertTrue(status["subscriptions"][0]["diagnostics"]["locked"])

    def test_long_delay_does_not_block_worker(self):
        with (
            patch(
                "novel_policy._get", return_value=b"User-agent: *\nCrawl-delay: 86400"
            ),
            patch("novel_policy.time.sleep") as sleep,
        ):
            with self.assertRaises(PermissionError):
                PublicAccess({"www.17k.com"}, max_interval=30).allowed(BOOK)
            sleep.assert_not_called()
