import json
import os
import sqlite3
import tempfile
import unittest
import zipfile
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import archive
import ledger
from test_manga import SPEC, URL, sample_cbz
from test_novel import LIN, chapter, info, png


class Flow(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, MIN_FREE_MIB="0"))
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.paths = [
            self.dir / name for name in ("state", "cache", "media", "studio", "config")
        ]
        for d in self.paths + [self.dir / "media/manga", self.dir / "media/novel"]:
            d.mkdir()
        self.lib = ledger.Library(*self.paths)
        self.api = self.lib.call
        self.catalog = dict(
            title="样书", url=URL, chapters=[dict(key="1", title="第一话", volume="2")]
        )
        self.enterContext(patch("manga.inspect_source", return_value=self.catalog))
        self.collect = self.enterContext(patch("manga.collect", self.produce))
        self.writes = 0

    def produce(self, spec, dest, done, chapter, catalog):
        if "1" not in done:
            self.writes += 1
            path = dest / "temp.cbz"
            sample_cbz(path)
            yield dict(catalog["chapters"][0], path=path)

    def status(self):
        return self.api("get_library_status", {})

    def job(self, jid):
        return self.api("get_download_status", dict(jobId=jid))["jobs"][0]

    def test_full_and_incremental(self):
        sub = self.api("add_subscription", SPEC)
        self.assertEqual(self.api("update_library", {})["jobIds"], [sub["jobId"]])
        self.assertTrue(self.lib.tick())
        self.assertEqual(self.job(sub["jobId"])["state"], "completed")
        item = self.status()["artifacts"][0]
        self.assertTrue(
            self.api("verify_archive", dict(artifactId=item["artifactId"]))["verified"]
        )
        path = self.paths[2] / "manga" / item["path"]
        with zipfile.ZipFile(path) as z:
            self.assertIn("<Volume>2</Volume>", z.read("ComicInfo.xml").decode())
        self.api("add_subscription", dict(SPEC, url="https://jjmhw.cc/book/1"))
        self.lib.tick()
        self.assertEqual(self.writes, 1)
        self.assertEqual(self.status()["counts"]["items"], 1)
        path.write_bytes(b"corrupt")
        with self.assertRaises(zipfile.BadZipFile):
            self.api("verify_archive", dict(artifactId=item["artifactId"]))

    def test_legacy_safe(self):
        old = self.paths[2] / "manga/样书/第001话.cbz"
        old.parent.mkdir()
        old.write_bytes(b"old")
        jid = self.api("add_subscription", SPEC)["jobId"]
        self.lib.tick()
        self.assertEqual(self.job(jid)["state"], "review")
        self.assertEqual(old.read_bytes(), b"old")
        self.assertEqual(self.writes, 0)

    def test_history(self):
        settings = self.paths[3] / "bangumi-manga"
        settings.mkdir()
        (settings / "123.json").write_text(
            json.dumps(dict(title="样书", subjectId=42, mangaId="123"))
        )
        with closing(
            sqlite3.connect(self.paths[2] / "manga/.studio-download-history.sqlite3")
        ) as c:
            c.execute("CREATE TABLE completed(mangaId,chapterName,archiveState)")
            c.execute("INSERT INTO completed VALUES('123','第001话','archived')")
            c.commit()
        self.api("add_subscription", SPEC)
        self.lib.tick()
        self.assertEqual(self.writes, 0)

    def test_locked(self):
        self.catalog["title"] = "别名"
        jid = self.api("add_subscription", SPEC)["jobId"]
        self.lib.tick()
        self.assertEqual(self.job(jid)["state"], "review")
        self.catalog["summary"] = "自動"
        (self.paths[4] / "overrides.json").write_text(
            json.dumps({"manga:42": dict(aliases=["别名"], summary="人工")})
        )
        self.api("update_library", {})
        self.lib.tick()
        self.assertEqual(
            self.status()["subscriptions"][0]["metadata"]["summary"], "人工"
        )
        self.assertEqual(self.writes, 1)

    def test_recover(self):
        jid = self.api("add_subscription", SPEC)["jobId"]
        original = ledger.publish

        def interrupt(*args):
            original(*args)
            raise KeyboardInterrupt()

        with patch("ledger.publish", interrupt), self.assertRaises(KeyboardInterrupt):
            self.lib.tick()
        self.lib = ledger.Library(*self.paths)
        self.lib.tick()
        self.assertEqual(self.job(jid)["state"], "completed")
        self.assertEqual(self.status()["counts"]["items"], 1)
        self.assertEqual(self.writes, 1)

    def test_disk(self):
        jid = self.api("add_subscription", SPEC)["jobId"]
        with patch.dict(os.environ, MIN_FREE_MIB="9999999999"):
            self.lib.tick()
        self.assertEqual(self.job(jid)["state"], "retry")
        self.assertEqual(self.writes, 0)

    def test_paused_repair_single(self):
        sid = self.api("add_subscription", dict(SPEC, paused=True))["subscriptionId"]
        self.assertFalse(self.lib.tick())
        params = dict(subscriptionId=sid, url="https://jjmhw.cc/book/2")
        self.assertTrue(self.api("repair_source", params)["confirmRequired"])
        self.assertEqual(self.status()["subscriptions"][0]["spec"]["url"], URL)
        self.api("repair_source", dict(params, confirm=True))
        self.assertEqual(
            self.status()["subscriptions"][0]["spec"]["url"], params["url"]
        )
        jid = self.api("download_chapter", dict(subscriptionId=sid, chapter="1"))[
            "jobId"
        ]
        self.lib.tick()
        self.assertEqual(self.job(jid)["progress"], 1)

    def test_reject_repeated_and_damaged_pages(self):
        path = self.dir / "test.cbz"
        sample_cbz(path)
        with zipfile.ZipFile(path, "a") as z:
            z.writestr("1.png", z.read("000.png"))
        with self.assertRaises(archive.Review):
            archive.verify(path)
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("1.jpg", b"broken")
        with self.assertRaises(OSError):
            archive.verify(path)

    def test_novel_to_library(self):
        args = dict(
            title="星星", url=LIN, kind="novel", subjectId="123", engine="novel"
        )
        with (
            patch("novel._allowed", return_value=4),
            patch("novel._get", side_effect=png),
            patch("novel._page", side_effect=[info(), chapter(1), chapter(2), info()]),
        ):
            for fmt in ("epub", "txt"):
                jid = self.api("add_subscription", dict(args, format=fmt))["jobId"]
                self.lib.tick()
                result = self.job(jid)
                self.assertEqual(result["state"], "completed", result)
        self.assertEqual(self.status()["counts"]["items"], 2)

    def test_due_and_retries(self):
        with patch("ledger.now", return_value=100):
            jid = self.api("add_subscription", dict(SPEC, intervalHours=1))["jobId"]
            with patch("manga.inspect_source", side_effect=RuntimeError("暂时不可用")):
                self.lib.tick()
            self.assertEqual(self.job(jid)["state"], "retry")
            self.assertFalse(self.lib.tick())
        with patch("ledger.now", return_value=190):
            self.assertTrue(self.lib.tick())
            self.assertEqual(self.job(jid)["attempts"], 2)
            self.assertEqual(self.job(jid)["state"], "completed")
        with patch("ledger.now", return_value=3700):
            self.assertTrue(self.lib.tick())
            self.assertEqual(self.status()["counts"]["jobs"], 2)
            self.assertEqual(self.writes, 1)
            self.assertFalse(self.lib.tick())
        with patch("ledger.now", return_value=4000):
            self.api("add_subscription", dict(SPEC, paused=True))
        with patch("ledger.now", return_value=7800):
            self.assertFalse(self.lib.tick())

    def test_mismatched_old_edition_even_if_empty(self):
        marker = self.paths[2] / "manga/样书/.studio-series.json"
        marker.parent.mkdir()
        marker.write_text('{"sourceId":99,"mangaId":55}')
        jid = self.api("add_subscription", SPEC)["jobId"]
        self.lib.tick()
        self.assertEqual(self.job(jid)["state"], "review")
        self.assertEqual(self.writes, 0)

    def test_link_race_preserves_existing_bytes(self):
        source = self.paths[1] / "in.cbz"
        sample_cbz(source)
        root = self.paths[2] / "manga"

        def create_before_link(path, _):
            (root / path).write_bytes(b"original")

        with self.assertRaises(archive.Review):
            archive.publish(
                source,
                root,
                SPEC,
                self.catalog["chapters"][0],
                archive.verify(source)["fingerprint"],
                create_before_link,
            )
        self.assertEqual(next(root.rglob("*.cbz")).read_bytes(), b"original")

    def test_wrong_subject_and_scope(self):
        self.api("add_subscription", SPEC)
        with self.assertRaises(archive.Review):
            self.api("add_subscription", dict(SPEC, subjectId="43"))
        with self.assertRaises(ValueError):
            self.api("update_library", dict(subscriberId="wrong"))
        with self.assertRaises(ValueError):
            self.api(
                "download_chapter",
                dict(
                    subscriptionId=self.status()["subscriptions"][0]["subscriptionId"],
                    chapter="../",
                ),
            )
