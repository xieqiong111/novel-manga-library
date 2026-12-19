import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import bili_index as index
import novel
from archive import Review, verify

BOOK = "https://www.bilinovel.net/novel/2059.html"
LN = "https://lnovel.org/books-1697"
SHELF = (
    "<title>轻小说文库_哔哩轻小说</title>"
    + "".join(
        f'<a class="book-layout" href="/novel/{n}.html"><img alt="{s}"><span class="book-author"><svg><title>作者</title></svg>作者名</span></a>'
        for n, s in [
            (2059, "安達與島村"),
            (1667, "刀剑神域 Sword Art Online"),
            (1, "书一"),
            (2, "书二"),
            (3, "书三"),
        ]
    )
    + f'<a href="{index.PAGE.format(10)}">10</a>'
)
LINFO = '<main><h1>安达与岛村</h1><dt>作者</dt><dd><a>入间人间</a></dd><meta property="og:image" content="/uploads/cover.webp"><div id="volumes"><div class="accordion-item"><a class="accordion-button">第一卷</a><div class="list-group"><a href="/chapters-43867">制服</a></div></div></div></main>'
LBODY = '<main><h1>制服</h1><div id="chaptersShowContent"><p>公开段落</p></div></main>'


class JapaneseTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(os.environ, BILI_INDEX_DIR=str(self.root), MIN_FREE_MIB="0")
        )

    def test_shelf_not_hot_search(self):
        self.assertTrue(index.refresh(lambda u: SHELF))
        with patch("novel._results", return_value=[]):
            r = novel.search_report("安达与岛村")
            self.assertEqual(r["sources"]["bilinovel"]["indexed"], 5)
            self.assertEqual(r["results"][0]["url"], BOOK)
            self.assertEqual(r["results"][0]["author"], "作者名")
            self.assertEqual(novel.search("刀劍神域")[0]["sourceId"], "1667")
            self.assertFalse(novel.search("不存在的书名"))
        before = index.index_file().read_bytes()
        with self.assertRaises(Review):
            index.refresh(
                lambda u: (
                    '<title>轻小说搜索-哔哩轻小说</title><a href="/novel/2059.html">推荐</a>'
                )
            )
        self.assertEqual(index.index_file().read_bytes(), before)

    def test_pagination_cooldown_and_cache(self):
        when = int(time.time())
        paths = []

        def page(u):
            paths.append(u)
            return SHELF

        for _ in range(5):
            self.assertTrue(index.refresh(page, when))
        self.assertEqual(paths[-1], index.BASE + index.PAGE.format(2))
        self.assertFalse(index.refresh(page, when + 899))
        self.assertTrue(index.refresh(page, when + 900))
        self.assertEqual(paths[-1], index.BASE + index.PAGE.format(3))
        with patch("bili_index.time.time", return_value=when + index.WINDOW + 1000):
            self.assertFalse(index.lookup()[0])

    def test_volume_hole_never_renumbers(self):
        def vol(n, ok):
            return dict(
                name=f"卷{n}",
                chapters=[
                    dict(
                        name="文本",
                        url=f"https://www.bilinovel.net/novel/2059/{n}.html"
                        if ok
                        else None,
                    )
                ],
            )

        data = dict(
            novel=dict(title="安达", author="入间", status="连载"),
            volumes=[vol(1, True), vol(2, False), vol(3, True)],
        )
        spec = dict(url=BOOK, engine="bnp")
        with (
            patch("novel._allowed", return_value=4),
            patch("novel._bnp", return_value=data),
        ):
            info = novel.inspect_source(spec, self.root)
        self.assertEqual([v["volume"] for v in info["chapters"]], ["1", "3"])
        self.assertEqual(info["unlinked"], [{"volume": "2", "count": 1}])
        self.assertFalse(info["catalogComplete"])
        with patch("novel._pack", return_value=self.root / "ok.epub") as pack:
            for key in [None, "2"]:
                with self.assertRaisesRegex(Review, "缺链接"):
                    list(novel.collect(spec, self.root, set(), key, catalog=info))
            pack.assert_not_called()
            self.assertEqual(
                list(novel.collect(spec, self.root, set(), "3", catalog=info))[0][
                    "volume"
                ],
                "3",
            )
            self.assertEqual(pack.call_args.args[1]["volume"], "3")

    def test_lnovel_prefix_and_missing_cover(self):
        with patch(
            "novel._page",
            return_value='<title>轻小说百科</title><main><a href="/books-1697">安达与岛村</a></main>',
        ) as page:
            self.assertEqual(novel._results("lnovel", "安达")[0]["book_id"], "1697")
            self.assertIn("name_start", page.call_args.args[0])
        with (
            patch("novel._page", side_effect=[LINFO, LBODY]),
            patch("novel._image", side_effect=RuntimeError("lnovel.org HTTP 404")),
        ):
            it = novel.collect({"url": LN}, self.root, set(), "c43867")
            row = next(it)
            self.assertTrue(row["coverMissing"])
            self.assertEqual(verify(row["path"])["images"], 0)
            it.close()

    def test_reject_challenge_and_foreign_origin(self):
        for url in [
            "https://lnovel.org.evil/books-1",
            LN + "?x=1",
            "https://lnovel.org/chapters-1",
        ]:
            with self.assertRaises(Review):
                novel.validate_url(url)
        with (
            patch("novel._allowed"),
            patch(
                "novel._get",
                return_value=b"<html><title>Just a moment...</title>challenge-platform/scripts/jsd/main.js</html>",
            ),
        ):
            with self.assertRaises(Review):
                novel._page(LN)
        with patch(
            "novel._page",
            return_value=LINFO.replace(
                "/chapters-43867", "https://invalid.test/chapters-43867"
            ),
        ):
            with self.assertRaises(Review):
                novel.inspect_source({"url": LN}, self.root)
