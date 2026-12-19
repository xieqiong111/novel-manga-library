"""Public navigation only. A backup must match the work, the named volume and ordered chapter context."""

import json
import re
import unicodedata
from pathlib import Path
from lxml import html
from archive import Review, verify
import bili_index


def key(text):
    text = unicodedata.normalize("NFKC", text or "").casefold()
    return re.sub(r"[\W_]+", "", bili_index.simplified(text))


def plans(volumes, book):
    rows = [(n, c) for n, v in enumerate(volumes, 1) for c in v["chapters"]]
    for i, (n, row) in enumerate(rows[:-1]):
        nxt = rows[i + 1][1].get("url")
        if (
            row.get("url")
            or not row.get("name")
            or not nxt
            or not rows[i + 1][1].get("accessible", True)
            or not row.get("accessible", True)
        ):
            continue
        if not any(c.get("url") for c in volumes[n - 1]["chapters"]):
            continue
        if re.fullmatch(rf"https://www\.bilinovel\.net/novel/{book}/[0-9]+\.html", nxt):
            row["nextPublic"] = nxt


def resolve(book, item, occupied, page):
    base = "https://www.bilinovel.net"
    pattern = rf"/novel/{book}/[1-9][0-9]{{0,15}}\.html"
    if not item["nextPublic"].startswith(base) or not re.fullmatch(
        pattern, item["nextPublic"][len(base) :]
    ):
        raise Review("相邻章节书号不一致")
    raw = page(item["nextPublic"])
    doc = html.fromstring(raw)
    anchors = doc.cssselect("#footlink a.prevlink")
    targets = set(re.findall(r"url_previous:'([^']+)',url_next:'[^']*'", raw))
    if len(anchors) != 1 or len(targets) != 1:
        raise Review("上章导航不可用")
    label = anchors[0].text_content().strip()
    if not key(item["title"]) or key(label) != key(item["title"]):
        raise Review("上章标题不一致")
    relative = targets.pop()
    if not re.fullmatch(pattern, relative) or base + relative in occupied:
        raise Review("上章地址不属于本书或指向已有章节")
    address = base + relative
    doc = html.fromstring(page(address))
    if key(doc.xpath('string(//*[@id="atitle"])')) != key(
        item["title"]
    ) or not doc.cssselect("#acontent, .bcontent"):
        raise Review("找回的章节缺正文或标题不符")
    return address


def volkey(title, work):
    value = key(re.sub(r"(?<=\d)[.．](?=\d)", "点", title))
    prefix = key(work)
    if value.startswith(prefix):
        value = value[len(prefix) :]
    num = re.fullmatch(r"第?([0-9一二三四五六七八九十百零〇两]+)卷?", value)
    if not num:
        return value
    digits = "零一二三四五六七八九"
    token = num[1].replace("〇", "零").replace("两", "二")
    if token.isdecimal():
        return str(int(token))
    if re.fullmatch("[一二三四五六七八九]?十[一二三四五六七八九]?", token):
        a, b = token.split("十")
        return str(10 * (digits.index(a) if a else 1) + (digits.index(b) if b else 0))
    return str(digits.index(token)) if token in digits and len(token) == 1 else value


def chapkey(title):
    return key(re.sub(r"^\s*[0-9]{1,3}[.．、]\s*", "", title))


def match(meta, entry, alternate):
    if not key(meta["author"]) or key(meta["author"]) in {"未知", "佚名", "未知作者"}:
        return None
    if any(key(meta[f]) != key(alternate[f]) for f in ("author", "title")):
        return None
    volume = volkey(entry["title"], meta["title"])
    options = [
        v
        for v in alternate["chapters"]
        if volkey(v["title"], alternate["title"]) == volume
    ]
    if not volume or len(options) != 1:
        return None
    alt = options[0]
    if alt.get("lockedCount") or any(
        g["volume"] == alt["volume"] for g in alternate["gaps"]
    ):
        return None
    a = [chapkey(c["title"]) for c in entry["items"]]
    b = [chapkey(c["title"]) for c in alt["items"]]
    found = []
    for i, c in enumerate(entry["items"]):
        if not c.get("nextPublic"):
            continue
        if not a[i] or a.count(a[i]) != 1 or b.count(a[i]) != 1:
            return None
        j = b.index(a[i])
        # Require immediate neighbours or two preceding anchors at the end.
        offsets = [d for d in (-1, 1) if 0 <= i + d < len(a)]
        if len(offsets) == 1:
            offsets.append(2 * offsets[0])
        if len(offsets) != 2 or any(
            not (0 <= i + d < len(a) and 0 <= j + d < len(b))
            or len(a[i + d]) < 3
            or a[i + d] != b[j + d]
            or a.count(a[i + d]) != 1
            or b.count(a[i + d]) != 1
            for d in offsets
        ):
            return None
        if found and b.index(chapkey(found[-1]["title"])) >= j:
            return None
        found.append(alt["items"][j])
    return (alt, found, a == b) if found else None


def backup(meta, entry, cache):
    """For a missing navigation link, prepare a named supplement, never silently splice translations."""
    import novel

    hits = novel._results("lnovel", meta["title"])
    hits = [r for r in hits if key(r["title"]) == key(meta["title"])]
    if len(hits) != 1:
        raise Review("跨源书名不唯一或无结果")
    url = novel.validate_url("https://lnovel.org/books-" + str(hits[0]["book_id"]))
    alt = novel.inspect_source({"url": url}, cache)
    plan = match(meta, entry, alt)
    if not plan:
        raise Review("跨源作者、卷名、章名或相邻目录不一致")
    volume, items, complete = plan
    root = Path(cache) / "supplement" / novel._digest(url + entry["key"])
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    selected = dict(
        volume,
        items=items,
        key="extra-" + entry["key"],
        title=volume["title"] + " 补章",
    )
    for c in selected["items"]:
        ch = novel._download_chapter(alt, root, c)
        if chapkey(ch.get("title", "")) != chapkey(c["title"]):
            raise Review("备选章节正文标题不符")
    import tempfile

    with tempfile.TemporaryDirectory(dir=root) as tmp:
        out = Path(tmp) / "supplement.epub"
        novel._export(alt, selected, root, out, "epub")
        verify(out)
        record = dict(
            source=url,
            volume=volume["volume"],
            chapters=[i["key"] for i in items],
            originalVolume=entry["volume"],
            original=meta["url"],
            wholeVolume=False,
            aligned=complete,
            sourceId=alt["sourceId"],
        )
        manifest = Path(tmp) / "record.json"
        manifest.write_text(json.dumps(record, ensure_ascii=False))
        out.replace(root / "supplement.epub")
        manifest.replace(root / "record.json")
    return record
