"""Manual NAS smoke test, never scheduled. Disposable container only."""

import os
import tempfile
from pathlib import Path

import bili_index
import novel
from archive import Review, verify


def check():
    if (
        os.getenv("MIN_FREE_MIB") != "1"
        or Path("/state").exists()
        or Path("/media/novel").exists()
    ):
        raise RuntimeError("请在无书库挂载的临时容器内执行")
    with tempfile.TemporaryDirectory() as td:
        dest = Path(td)
        os.environ["BILI_INDEX_DIR"] = td
        bili_index.refresh(novel._page)
        print("index", bili_index.lookup()[1])
        for q in ["安达与岛村", "刀剑神域"]:
            r = novel.search_report(q)
            assert any(a["source"] == "bilinovel" for a in r["results"][:10]), q
            print(
                q,
                [(a["source"], a["sourceId"]) for a in r["results"]][:10],
                r["sources"]["lnovel"],
            )
        for book, key in [("1697", "c43867"), ("1759", "c45935")]:
            try:
                spec = {"url": "https://lnovel.org/books-" + book}
                i = novel.inspect_source(spec, dest)
                print(i["source"], i["title"], i["volumeCount"], i["chapterCount"])
                for fmt in ["txt", "epub"]:
                    it = novel.collect(
                        dict(spec, format=fmt), dest, set(), key, catalog=i
                    )
                    row = next(it)
                    count = verify(row["path"])["images"]
                    size = row["path"].stat().st_size
                    assert size > 2000
                    print(
                        book,
                        fmt,
                        size,
                        count,
                        "coverMissing",
                        row.get("coverMissing"),
                        "PASS",
                    )
                    it.close()
            except Exception as e:
                print("lnovel failure", book, type(e).__name__, str(e)[:140])
                raise
        spec = {"url": "https://www.bilinovel.net/novel/2059.html", "engine": "bnp"}
        i = novel.inspect_source(spec, dest)
        print(
            "Bili",
            i["title"],
            i["volumeCount"],
            i["chapterCount"],
            len(i["chapters"]),
            i["unlinked"],
        )
        assert any(n["volume"] == "3" for n in i["navigation"])
        for key in [n["volume"] for n in i["unlinked"]]:
            try:
                next(novel.collect(spec, dest, set(), key, catalog=i))
            except Review as e:
                print("refused", key, str(e))
            else:
                raise AssertionError("unexpected volume")
        it = novel.collect(spec, dest, set(), "17", catalog=i)
        row = next(it)
        result = verify(row["path"])
        print(
            "Bili epub",
            row["path"].stat().st_size,
            result["images"],
            len(row["chapterTitles"]),
            "PASS",
        )
        it.close()


if __name__ == "__main__":
    check()
