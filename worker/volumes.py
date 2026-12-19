"""Read-only compatibility with Studio's bangumi-manga and manga-volume-catalogs."""

import json
import re
import unicodedata
from collections import Counter
from pathlib import Path

from archive import norm
from manga import validate_url


def _read(path, limit):
    if path.is_symlink() or path.parent.is_symlink() or not path.is_file():
        return {}
    try:
        with path.open("rb") as file:
            raw = file.read(limit + 1)
        doc = json.loads(raw) if len(raw) <= limit else {}
        return doc if isinstance(doc, dict) else {}
    except (OSError, ValueError):
        return {}


def _match(settings, spec, info):
    """Bangumi identifies the work. The exact URL and Suwayomi source identify the edition."""
    url = validate_url(spec["url"])
    if info.get("url") != url:
        return
    bindings = settings / "bangumi-manga"
    if bindings.is_symlink():
        return
    for path in bindings.glob("*.json"):
        if not re.fullmatch("[1-9][0-9]{0,9}", path.stem):
            continue
        binding = _read(path, 4096)
        if (
            binding.get("mangaId") != path.stem
            or not binding.get("sourceId")
            or type(binding.get("subjectId")) is not int
            or str(binding["subjectId"]) != spec["subjectId"]
            or binding.get("title") != spec["title"]
        ):
            continue
        record = _read(settings / "manga-volume-catalogs" / path.name, 256000)
        if any(
            record.get(k) != binding[k] for k in ("mangaId", "sourceId", "subjectId")
        ):
            continue
        try:
            if validate_url(record.get("workUrl")) == url and isinstance(
                record.get("volumes"), list
            ):
                yield record["volumes"]
        except ValueError:
            continue


def _usable(row, volume):
    name = unicodedata.normalize("NFKC", row.get("title") or "")
    if re.search(
        r"[话話章节節回]\s*(?:[-–—_]\s*[0-9]|\(\s*[上下中0-9]|[上中下](?:篇|半)|前篇|后篇|後篇)",
        name,
    ):
        return False
    explicit = re.match(
        r"\s*(?:第?\s*(\d+)\s*[卷巻]|vol(?:ume)?\.?\s*(\d+))", name, re.I
    )
    if explicit and int(explicit[1] or explicit[2]) != volume:
        return False
    chapter = re.search(r"第\s*([0-9]+(?:\.[0-9]+)?)\s*[话話章节節回]", name)
    return not chapter or float(chapter[1]) == float(row["key"])


def apply_volumes(spec: dict, info: dict, settings: Path):
    """Only fill absent volume numbers when one unambiguous Studio catalog matches."""
    if spec.get("kind") != "manga" or not settings or settings.is_symlink():
        return
    names = [spec["title"], *(spec.get("metadata", {}).get("aliases") or [])]
    if not norm(info["title"]) or norm(info["title"]) not in {norm(x) for x in names}:
        return
    prefs = settings / "download-folders.json"
    options = _read(prefs, 65536).get("mangaArchive", {})
    if (
        not isinstance(options, dict)
        or options.get("mode") == "chapter"
        or (not options.get("mode") and options.get("enabled") is False)
    ):
        return
    supported = ["publisher", "opentome", "reference"]
    enabled = options.get("sources", supported)
    if not isinstance(enabled, list):
        return
    records = list(_match(settings, spec, info))
    if len(records) != 1 or not all(isinstance(row, dict) for row in records[0]):
        return
    volumes = records[0]
    counts = Counter(v["number"] for v in volumes if type(v.get("number")) is int)
    rows = info["chapters"]
    indexes = Counter(c["key"] for c in rows)
    chapters = {c["key"]: c for c in rows}
    ambiguous = set(info.get("ambiguous", []))
    owners = Counter(
        k
        for v in volumes
        if isinstance(v.get("chapters"), list)
        for k in v["chapters"]
        if isinstance(k, str)
    )
    for v in volumes:
        n, keys = v.get("number"), v.get("chapters")
        if (
            type(n) is not int
            or not 1 <= n <= 9999
            or counts[n] != 1
            or v.get("conflict")
            or v.get("confirmed") is not True
            or v.get("source") not in supported
            or v["source"] not in enabled
            or not isinstance(keys, list)
            or not 1 <= len(keys) <= 250
            or any(
                not isinstance(k, str)
                or not re.fullmatch(r"[0-9]{1,4}(?:\.[0-9]{1,4})?", k)
                or owners[k] != 1
                or k in ambiguous
                or indexes[k] > 1
                for k in keys
            )
        ):
            continue
        matches = [chapters[k] for k in keys if k in chapters]
        if any(
            (c.get("volume") and str(c["volume"]) != str(n)) or not _usable(c, n)
            for c in matches
        ):
            continue
        for row in matches:
            if not row.get("volume"):
                row["volume"] = str(n)
                row["volumeSource"] = "studio/" + v["source"]
    info["volumeCount"] = max(
        info.get("volumeCount") or 0,
        len({c["volume"] for c in rows if c.get("volume")}),
    )
