"""Read-only site checks. Run explicitly inside a disposable test container."""

import os
import tempfile
from pathlib import Path

import novel
from archive import Review, verify


def main():
    with tempfile.TemporaryDirectory() as folder:
        dest = Path(folder)
        report = novel.search_report("空白之旅")
        print("search", report["sources"])
        matches = [
            i
            for i in report["results"]
            if i["source"] == "17k" and i["sourceId"] == "3315103"
        ]
        print("17k sample in current listings", bool(matches))
        for site, url, cid in [
            ("17k", "https://www.17k.com/book/3315103.html", "c43959365"),
            ("sfacg", "https://book.sfacg.com/Novel/101382/", "c1434639"),
        ]:
            spec = {"url": url, "engine": "novel"}
            info = novel.inspect_source(spec, dest)
            assert info["source"] == site and info["title"] and info["author"]
            print(
                site,
                info["title"],
                info["chapterCount"],
                info["candidateCount"],
                info["emptyVolumes"],
                len(info["locked"]),
            )
            if site == "sfacg":
                assert info["locked"] and not info["catalogComplete"]
                try:
                    next(novel.collect(spec, dest, set(), catalog=info))
                except Review as exc:
                    assert "锁定" in str(exc)
                else:
                    raise AssertionError("Locked catalog accepted")
            for fmt in ("txt", "epub"):
                verified = 0
                for o in novel.collect(
                    dict(spec, format=fmt), dest, set(), cid, catalog=info
                ):
                    result = verify(o["path"])
                    size = o["path"].stat().st_size
                    assert size > 1000 and (fmt == "txt" or result["images"] > 0)
                    verified += 1
                    print(site, fmt, size, result["images"], "PASS")
                assert verified == 1
        try:
            novel._download_chapter(
                {"source": "sfacg"},
                dest,
                {
                    "key": "c6636030",
                    "title": "check",
                    "url": "https://m.sfacg.com/c/6636030/",
                },
            )
        except Review as e:
            assert "客户端" in str(e)
            print("SF app-only", str(e))
        else:
            raise AssertionError("Unexpected sample body, recheck if website changed")


if __name__ == "__main__":
    assert (
        os.getenv("MIN_FREE_MIB") == "1" and not Path("/state/worker.sqlite3").exists()
    ), "Run with disposable storage only"
    main()
