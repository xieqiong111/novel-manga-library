import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import novel
import novel_repair as repair
import studio_source as studio
from archive import Review, verify
from test_jp_sources import LINFO, LBODY, LN, BOOK

A = "https://www.bilinovel.net/novel/2059/"
NAV = """<div id="footlink"><a class="prevlink">第二话</a></div>
<script>url_previous:'/novel/2059/20.html',url_next:'/novel/2059/40.html'</script>"""
PAGE = '<div id="atitle">第二话</div><div id="acontent"><p>样文</p></div>'


class Rescue(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, MIN_FREE_MIB="0"))
        self.row = dict(title="第二话", nextPublic=A + "30.html", url=None)
        self.meta = dict(title="样本", author="作者甲", sourceId="2059", url=BOOK)
        self.v = dict(
            title="样本 10",
            volume="10",
            key="v10",
            items=[dict(title="第一话"), self.row, dict(title="第三话")],
        )
        self.alt = dict(
            self.meta,
            sourceId="1697",
            url=LN,
            gaps=[],
            chapters=[
                dict(
                    self.v,
                    title="第十卷",
                    volume="11",
                    cover=None,
                    items=[
                        dict(title="第一话"),
                        dict(title="第二话", key="c2"),
                        dict(title="第三话"),
                    ],
                )
            ],
        )

    def test_anchor(self):
        fetch = lambda u: NAV if u.endswith("30.html") else PAGE
        self.assertEqual(repair.resolve("2059", self.row, set(), fetch), A + "20.html")
        with self.assertRaises(Review):
            repair.resolve("2059", self.row, {A + "20.html"}, fetch)

    def test_cross_book_or_wrong_label(self):
        for raw in (
            NAV.replace("/2059/", "/22/"),
            NAV.replace("第二话", "下一页"),
            NAV.replace("20.html", "20_2.html"),
        ):
            with self.assertRaises(Review):
                repair.resolve("2059", self.row, set(), lambda u: raw)
        with self.assertRaises(Review):
            repair.resolve(
                "2059",
                self.row,
                set(),
                lambda u: (
                    NAV if u.endswith("30.html") else PAGE.replace("第二话", "其他章节")
                ),
            )

    def test_exact_context_not_position(self):
        self.assertEqual(repair.match(self.meta, self.v, self.alt)[0]["volume"], "11")
        self.assertNotEqual(repair.volkey("99.9", "样本"), repair.volkey("999", "样本"))
        self.assertIsNone(
            repair.match(self.meta, self.v, dict(self.alt, author="作者乙"))
        )
        self.assertIsNone(
            repair.match(
                self.meta, self.v, dict(self.alt, chapters=self.alt["chapters"] * 2)
            )
        )
        self.alt["chapters"][0]["items"][0]["title"] = "序章"
        self.assertIsNone(repair.match(self.meta, self.v, self.alt))

    def test_catalog_reserves_shift(self):
        rows = [
            dict(name="第一话", url=A + "10.html"),
            dict(name="第二话", url=None),
            dict(name="第三话", url=A + "30.html"),
        ]
        with (
            patch("novel._allowed", return_value=4),
            patch(
                "novel._bnp",
                return_value=dict(
                    novel=dict(self.meta, status=""),
                    volumes=[dict(name="样本 10", chapters=rows)],
                ),
            ),
        ):
            i = novel.inspect_source(dict(url=BOOK), self.root)
        self.assertEqual(
            (i["chapterCount"], i["candidateCount"], i["unlinked"]), (3, 3, [])
        )
        self.assertFalse(i["catalogComplete"])
        with patch("novel._page", side_effect=[NAV, PAGE]):
            novel._resolve_links(i, i["chapters"][0], self.root)
        self.assertEqual(i["chapters"][0]["items"][1]["url"], A + "20.html")

    def test_backup_quarantined(self):
        self.alt.update(description="", tags=[])
        with (
            patch("novel._page", return_value="<html></html>"),
            patch("novel._results", return_value=[dict(title="样本", book_id="1697")]),
            patch("novel.inspect_source", return_value=self.alt),
            patch(
                "novel._download_chapter",
                return_value=dict(title="第二话", content="第二话样文", extra={}),
            ),
        ):
            with self.assertRaisesRegex(Review, "lnovel:1697"):
                novel._resolve_links(
                    dict(self.meta, chapters=[self.v]), self.v, self.root
                )
        verify(next(self.root.glob("supplement/*/supplement.epub")))
        self.assertIsNone(self.row["url"])

    def test_studio_guard_and_export(self):
        with patch("novel._page", return_value=LINFO):
            i = novel.inspect_source(dict(url=LN), self.root)
        p = dict(volumes=["1"], revision=studio.signature(i))
        for invalid in (
            dict(p, revision="old"),
            dict(p, volumes=["1", "1"]),
            dict(p, volumes=["9"]),
        ):
            with self.assertRaises(Review), studio.export(i, invalid):
                pass
        with (
            patch.object(studio, "CACHE", self.root),
            patch("novel._page", return_value=LBODY),
            patch("novel._image", return_value=None),
        ):
            with studio.export(i, p) as f:
                verify(f)
            self.assertFalse(f.exists())
            with self.assertRaises(BrokenPipeError), studio.export(i, p, lambda: True):
                pass
