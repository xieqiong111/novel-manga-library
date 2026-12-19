import json
import tempfile
import unittest
from pathlib import Path

from volumes import apply_volumes


class VolumeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.settings = Path(tmp.name)
        self.spec = dict(
            kind="manga",
            title="样书",
            subjectId="11",
            url="https://manhua.zaimanhua.com/details/7",
        )
        self.info = dict(
            title="样书",
            url=self.spec["url"],
            chapters=[
                dict(title=f"第{i}话", key=str(i), volume="") for i in range(1, 4)
            ],
        )
        binding = dict(mangaId="9", sourceId="314", subjectId=11, title="样书")
        self.data = dict(
            binding,
            workUrl="https://zaimanhua.com/details2/7",
            volumes=[
                dict(number=1, chapters=["1", "2"], confirmed=True, source="publisher")
            ],
        )
        self.binding = self.settings / "bangumi-manga" / "9.json"
        self.cat = self.settings / "manga-volume-catalogs" / "9.json"
        for path in (self.binding, self.cat):
            path.parent.mkdir()
        self.binding.write_text(json.dumps(binding))

    def apply(self):
        self.cat.write_text(json.dumps(self.data))
        apply_volumes(self.spec, self.info, self.settings)
        return [row["volume"] for row in self.info["chapters"]]

    def test_match(self):
        self.assertEqual(self.apply(), ["1", "1", ""])
        self.assertEqual(self.info["volumeCount"], 1)
        self.assertEqual(self.info["chapters"][0]["volumeSource"], "studio/publisher")

    def test_edition_boundary(self):
        for field, wrong in [
            ("sourceId", "other"),
            ("mangaId", "1000"),
            ("subjectId", 14),
            ("workUrl", "https://manhua.zaimanhua.com/details/8"),
        ]:
            correct = self.data[field]
            self.data[field] = wrong
            self.assertEqual(self.apply(), ["", "", ""])
            self.data[field] = correct
        self.spec["title"] = "同名异版"
        self.assertEqual(self.apply(), ["", "", ""])

    def test_exclusions(self):
        for item in (
            {"confirmed": False},
            {"source": "unknown"},
            {"conflict": True},
            {"chapters": ["2", "2"]},
        ):
            self.data["volumes"][0].update(item)
            self.assertEqual(self.apply(), ["", "", ""])
            self.data["volumes"][0] = dict(
                number=1, chapters=["1", "2"], confirmed=True, source="publisher"
            )
        self.data["volumes"].append(
            dict(number=2, chapters=["2", "3"], confirmed=True, source="opentome")
        )
        self.assertEqual(self.apply(), ["", "", ""])

    def test_no_override_and_split(self):
        row = self.info["chapters"][0]
        row["volume"] = "9"
        self.assertEqual(self.apply(), ["9", "", ""])
        row["volume"] = ""
        for title in ["第1话（上）", "第2卷 第1話", "第17话"]:
            row["title"] = title
            self.assertEqual(self.apply(), ["", "", ""])

    def test_disabled_source_and_symlinks(self):
        prefs = self.settings / "download-folders.json"
        prefs.write_text(json.dumps({"mangaArchive": {"sources": ["reference"]}}))
        self.assertEqual(self.apply(), ["", "", ""])
        prefs.write_text(json.dumps({"mangaArchive": {"mode": "chapter"}}))
        self.assertEqual(self.apply(), ["", "", ""])
        prefs.write_text("{}")
        target = self.settings / "other"
        self.cat.rename(target)
        self.cat.symlink_to(target)
        apply_volumes(self.spec, self.info, self.settings)
        self.assertFalse(any(c["volume"] for c in self.info["chapters"]))
