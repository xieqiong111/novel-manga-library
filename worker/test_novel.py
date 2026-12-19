"""Run the real pinned search parsers, chapter parsers and EPUB builder without internet."""

import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import novel
from archive import Review, verify
from novel_policy import PublicAccess
from PIL import Image

LIN = "https://www.linovel.net/book/23.html"
SF = "https://m.sfacg.com/b/45/"
BNP = "https://www.bilinovel.net/novel/77.html"


def info(chapters=(1, 2)):
    links = "".join(f'<a href="/book/23/{i}.html">章{i}</a>' for i in chapters)
    return f"""
    <meta property="og:title" content="星星"/><meta property="og:image" content="/cover.png"/>
    <div class="section-list"><div class="section" data-index-name="v">
    <h2 class="volume-title">第1卷</h2><div class="chapter-list">{links}</div></div></div>"""


def chapter(i):
    return f"""
    <div class="article-title">章{i}</div>
    <div class="article-text"><p class="l"> 例子{i} &amp; &lt;插图&gt;\u200b </p>
    <p class="l-image"><img src="https://rin.linovel.net/p.png"/></p></div>"""


def png(url, limit):
    data = io.BytesIO()
    Image.new("RGB", (5, 4), "blue" if "rin." in url else "red").save(
        data, format="PNG"
    )
    return data.getvalue()


class NovelTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache = Path(tmp.name)
        self.spec = {"url": LIN, "engine": "novel"}
        self.enterContext(patch.dict(os.environ, MIN_FREE_MIB="0"))

    def test_url(self):
        self.assertEqual(
            novel.validate_url("http://www.linovelib.com/novel/77.html"), BNP
        )
        self.assertEqual(novel.validate_url("http://m.sfacg.com/i/45"), SF)
        for url in (
            LIN + "?key=abc",
            LIN + "/../",
            LIN.replace("www.", "user@www."),
            "https://127.0.0.1/",
            "https://www.bilinovel.net.evil/novel/77.html",
        ):
            with self.assertRaises(Review):
                novel.validate_url(url)

    def test_robots(self):
        rules = b"User-agent: *\nDisallow: /*.php$\nCrawl-delay: 9"
        access = PublicAccess({"www.linovel.net"})
        with patch("novel_policy._get", return_value=rules) as fetch:
            self.assertEqual(access.allowed(LIN, reserve=False), 9)
            with self.assertRaises(PermissionError):
                access.allowed("https://www.linovel.net/test.php", reserve=False)
            with self.assertRaises(ValueError):
                access.allowed("https://www.linovel.net.evil/test", reserve=False)
            self.assertEqual(fetch.call_count, 1)

    def test_search(self):
        def search_page(url):
            if "sfacg" in url:
                return json.dumps(
                    {
                        "Novels": [
                            {"NovelID": 45, "NovelName": "星星", "AuthorName": "小谭"},
                            {
                                "NovelID": 46,
                                "NovelName": "热门推荐",
                                "AuthorName": "小董",
                            },
                        ]
                    }
                )
            return (
                '<a class="search-book" href="/book/23.html">'
                '<div class="book-name">星星</div><div class="book-extra">小谭</div></a>'
            )

        with patch("novel._page", side_effect=search_page):
            results = novel.search("星星")
        self.assertEqual({r["url"] for r in results}, {LIN, SF})
        self.assertEqual(sum(bool(r.get("preferred")) for r in results), 1)
        with patch(
            "novel._page", side_effect=lambda u: search_page(u).replace("小谭", "阿夜")
        ):
            self.assertFalse(any(r.get("preferred") for r in novel.search("星星")))

    def test_sf_public_catalog_and_txt(self):
        data = [
            '<span class="book_newtitle">星星</span>',
            '<div class="mulu">第1卷</div><div><ul class="mulu_list"><a href="/c/32/"><li>章1</li></a></ul></div>',
            '<div class="yuedu Content_Frame"><div><p>正文</p></div></div>',
        ]
        with patch("novel._page", side_effect=data):
            iterator = novel.collect(
                {"url": SF, "engine": "novel", "format": "txt"},
                self.cache,
                set(),
                "c32",
            )
            row = next(iterator)
            self.assertEqual(row["path"].read_text(), "章1\n\n正文\n")
            iterator.close()

    @patch("novel._allowed", return_value=4)
    @patch("novel._get", side_effect=png)
    def test_epub_incremental_and_txt(self, get, allow):
        with patch(
            "novel._page", side_effect=[info([1, 1, 2]), chapter(1), chapter(2)]
        ) as page:
            it = novel.collect(self.spec, self.cache, set())
            row = next(it)
            self.assertEqual(row["chapterTitles"], ["章1", "章2"])
            self.assertEqual(verify(row["path"])["images"], 2)
            with ZipFile(row["path"]) as z:
                self.assertIn("章2", z.read("OEBPS/nav.xhtml").decode())
                text = z.read("OEBPS/Text/c1.xhtml").decode()
                self.assertIn("&amp; &lt;插图&gt;", text)
                self.assertIn("../Images/", text)
                self.assertNotIn("\u200b", text)
            self.assertEqual(page.call_count, 3)
            it.close()
        with patch("novel._page", return_value=info()):
            self.assertEqual(
                list(novel.collect(self.spec, self.cache, {row["key"]})), []
            )
        with patch("novel._page", side_effect=[info([1, 2, 3]), chapter(3)]) as page:
            it = novel.collect(dict(self.spec, format="txt"), self.cache, {row["key"]})
            new = next(it)
            self.assertNotEqual(new["key"], row["key"])
            self.assertEqual(page.call_count, 2)
            self.assertIn("例子3", new["path"].read_text())
            self.assertIn("例子1", new["path"].read_text())
            it.close()

    def test_refuse_missing_paid_duplicate_and_resume(self):
        spec = dict(self.spec, format="txt")
        for invalid in ("本章为VIP章节", "<body>请登录</body>", chapter(1)):
            with (
                patch(
                    "novel._page",
                    side_effect=[info(), chapter(1), invalid]
                    if invalid == "本章为VIP章节"
                    else [info(), invalid],
                ),
                self.assertRaises(Review),
            ):
                list(novel.collect(spec, self.cache, set()))

    def test_missing_ids_and_discontinuous_labels(self):
        with patch("novel._page", return_value=info()):
            row = novel.inspect_source(self.spec, self.cache)
            self.assertEqual(
                list(novel.collect(self.spec, self.cache, {row["chapters"][0]["key"]})),
                [],
            )
        with (
            patch("novel._page", return_value=info([2])),
            self.assertRaisesRegex(Review, "此前收录"),
        ):
            list(novel.collect(self.spec, self.cache, set()))
        incomplete = info([1, 3]).replace("章1", "第1章").replace("章3", "第3章")
        with patch("novel._page", return_value=incomplete):
            row = novel.inspect_source(self.spec, self.cache)
            self.assertEqual(row["gaps"], [{"volume": "1", "start": 2, "end": 2}])
            with self.assertRaisesRegex(Review, "跳章"):
                list(novel.collect(self.spec, self.cache, set(), "1"))

    def test_bnp_catalog_and_real_output_shape(self):
        meta = {"title": "星星", "author": "小谭", "status": "连载中", "alias": "Star"}
        chapter_list = [
            {"name": "第一章", "url": "https://www.bilinovel.net/novel/77/123.html"}
        ]

        def call(cmd, **kwargs):
            self.assertIn("--require-public-sources", cmd)
            if "volumes" in cmd:
                data = {
                    "novel": meta,
                    "volumes": [{"name": "卷一", "chapters": chapter_list}],
                }
            else:
                path = Path(cmd[cmd.index("--output-dir") + 1]) / "book.epub"
                with ZipFile(path, "w") as z:
                    z.writestr(
                        "OEBPS/chapter000001.xhtml",
                        "<html><head><title>第一章</title></head>"
                        "<body><div class='chapter-title'>第一章</div><p>文字</p></body></html>",
                    )
                data = {
                    "novel": meta,
                    "artifacts": [{"path": str(path), "chapters": 1}],
                }
            return novel.subprocess.CompletedProcess(
                cmd,
                0,
                stdout=json.dumps(
                    {"type": "result", "ok": True, "command": cmd[1], "data": data}
                ).encode(),
            )

        with (
            patch("novel._allowed", return_value=4),
            patch("novel.subprocess.run", side_effect=call),
        ):
            itr = novel.collect(
                {"url": BNP, "engine": "bnp", "format": "txt"}, self.cache, set(), "1"
            )
            self.assertEqual(next(itr)["path"].read_text(), "第一章\n\n文字\n")
            itr.close()
            chapter_list[0]["url"] = None
            with self.assertRaises(Review):
                novel.inspect_source({"url": BNP, "engine": "bnp"}, self.cache)


if __name__ == "__main__":
    unittest.main()
