"""Canonical identities and operator-owned overrides. Never writes to Studio."""

import json
import re
import sqlite3
from decimal import Decimal
from urllib.parse import urlparse

from archive import Review, component, norm

FIELDS = (
    "originalTitle",
    "aliases",
    "author",
    "illustrator",
    "publisher",
    "summary",
    "cover",
    "tags",
    "status",
    "volumeCount",
    "chapterCount",
)


def metadata(spec, info, previous, manual):
    title = spec["title"]
    aliases = spec.get("metadata", {}).get("aliases") or []
    names = [title, *aliases, *manual.get("aliases", [])]
    if not norm(info["title"]) or norm(info["title"]) not in {norm(x) for x in names}:
        raise Review("来源标题不匹配，请核对版本并由管理员确认别名")
    if manual.get("blocked"):
        raise Review("管理员暂停此作品")
    record = {
        **previous,
        "title": title,
        "kind": spec["kind"],
        "subjectId": spec["subjectId"],
    }
    source = dict(info)
    source["summary"] = info.get("summary") or info.get("description")
    source["chapterCount"] = info.get("chapterCount") or len(info["chapters"])
    source["volumeCount"] = info.get("volumeCount") or len(
        {c.get("volume") for c in info["chapters"] if c.get("volume")}
    )
    for field in FIELDS:
        for obj in (source, spec.get("metadata", {}), manual):
            value = obj.get(field)
            if field in manual and obj is manual:
                record[field] = value
            elif value and (
                not record.get(field)
                or field in ("volumeCount", "chapterCount", "status")
                or obj is not source
            ):
                if (
                    field == "summary"
                    and record.get(field)
                    and re.search("[ぁ-ヿ]", str(value))
                ):
                    continue
                record[field] = value
        record.setdefault(field, [] if field in ("aliases", "tags") else "")
    record["aliases"] = list(
        dict.fromkeys([*record["aliases"], *aliases, info["title"]])
    )
    record["url"] = spec["url"]
    record["sourceId"] = str(info.get("sourceId") or urlparse(spec["url"]).path)
    record["engine"] = spec["engine"]
    record["lockedFields"] = sorted(set(manual).intersection(FIELDS))
    return record


def legacy(root, spec, settings, manual, known):
    """Do not adopt an unbound directory; consult old chapter records read-only."""
    directory = root / component(spec["title"])
    if directory.is_symlink():
        raise Review("书库目录不能是符号链接")
    keys = set(str(x) for x in manual.get("skipKeys", []))
    ids = []
    markers = set()
    if spec["kind"] == "manga":
        for file in (settings / "bangumi-manga").glob("*.json"):
            row = json.loads(file.read_text())
            if component(row["title"]) == directory.name:
                if str(row["subjectId"]) != spec["subjectId"]:
                    raise Review("已有 Studio 目录绑定了其他作品")
                ids.append(str(row["mangaId"]))
                markers.add((str(row.get("sourceId", "")), str(row["mangaId"])))
        marker = directory / ".studio-series.json"
        if marker.is_symlink():
            raise Review("旧书标记不能是符号链接")
        if marker.is_file():
            ref = json.loads(marker.read_text())
            if (str(ref.get("sourceId")), str(ref.get("mangaId"))) not in markers:
                raise Review("旧目录的 Studio 版本标记不匹配")
        history = root / ".studio-download-history.sqlite3"
        if ids and history.is_file() and not history.is_symlink():
            db = sqlite3.connect(history.as_uri() + "?mode=ro", uri=True)
            try:
                for mid in ids:
                    for (name,) in db.execute(
                        "SELECT chapterName FROM completed WHERE mangaId=? AND archiveState='archived'",
                        (mid,),
                    ):
                        match = re.match(
                            r"^(?:第\s*|ch(?:apter)?\.?\s*)?(\d+(?:\.\d+)?)", name, re.I
                        )
                        if match:
                            keys.add(format(Decimal(match[1]).normalize(), "f"))
            finally:
                db.close()
    if not directory.exists():
        return keys
    for file in directory.rglob("*"):
        if file.is_symlink():
            raise Review("旧目录含符号链接")
        if file.suffix.lower() not in (".cbz", ".epub", ".txt", ".pdf", ".cbr", ".zip"):
            continue
        if file.relative_to(root).as_posix() in known:
            continue
        match = re.match(r"^第0*(\d+(?:\.\d+)?)话", file.name)
        if ids and match and file.suffix.lower() == ".cbz":
            keys.add(match[1])
        elif not manual.get("acceptExisting"):
            raise Review("发现旧版或合卷文件，请先人工核对 skipKeys 和 acceptExisting")
    return keys
