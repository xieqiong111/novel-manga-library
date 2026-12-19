"""Manual test only. Supply on stdin to a disposable Worker, never the production process."""

import os
from pathlib import Path

if os.getenv("MIN_FREE_MIB") != "1" or any(
    Path(p).exists()
    for p in ["/state", "/media/novel", "/run/worker.token", "/bili-index"]
):
    raise SystemExit("只在无存储挂载的测试容器执行")
import novel, novel_repair
from archive import verify

d = Path("/tmp")
spec = {"url": "https://www.bilinovel.net/novel/2059.html", "engine": "bnp"}
b = novel.inspect_source(spec, d)
print(
    "bili", len(b["chapters"]), b["chapterCount"], len(b["navigation"]), b["unlinked"]
)
assert len(b["chapters"]) == 18 and len(b["navigation"]) == 7
alt = novel.inspect_source({"url": "https://lnovel.org/books-1697"}, d)
for v in b["chapters"]:
    if not any(c.get("nextPublic") for c in v["items"]):
        continue
    plan = novel_repair.match(b, v, alt)
    print(
        "plan",
        v["volume"],
        (plan[0]["volume"], [a["key"] for a in plan[1]], plan[2]) if plan else None,
        flush=True,
    )
for i in [2, 9]:
    record = novel_repair.backup(b, b["chapters"][i], d)
    assert (record["volume"], record["chapters"]) == {
        2: ("3", ["c56606"]),
        9: ("11", ["c120265"]),
    }[i]
    print("supplement", record, flush=True)
for v in b["chapters"]:
    if not any(c.get("nextPublic") for c in v["items"]) or v["volume"] == "3":
        continue
    novel._resolve_links(b, v, d)
    print(
        "checked",
        v["volume"],
        len([c for c in v["items"] if c.get("nextPublic") and c.get("url")]),
        flush=True,
    )
it = novel.collect(spec, d, set(), "3", catalog=b)
row = next(it)
assert len(row["chapterTitles"]) == 8 and verify(row["path"])["images"] >= 1
print(
    "V3",
    row["path"].stat().st_size,
    len(row["chapterTitles"]),
    verify(row["path"])["images"],
    "PASS",
)
it.close()
