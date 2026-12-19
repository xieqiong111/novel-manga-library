"""manga-downloader v28.2.0. Only the worker owns cache. No media mounts passed as output."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import tempfile
from collections import Counter
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit

import yaml
from archive import Review, space
from novel_policy import PublicAccess

ZAI = "manhua.zaimanhua.com"
API = "https://v4api.zaimanhua.com/api/v1/comic2/"
GUYA = "guya.cubari.moe"
SITES = {ZAI: "Zaimanhua", "jjmhw.cc": "PlainHTML", GUYA: "Guya", "danke.moe": "Guya"}
BATCH = 8
_access = PublicAccess({*SITES, "v4api.zaimanhua.com", "images.zaimanhua.com"})


def validate_url(url: str) -> str:
    """Canonicalise known series links, never promote a reader link to full-series scope."""
    if (
        not isinstance(url, str)
        or len(url) > 1024
        or re.search(r"[\x00-\x20\\?#\x7f]", url)
    ):
        raise Review("需要不含参数的漫画作品链接")
    parsed = urlsplit(url)
    host = parsed.netloc.lower()
    if parsed.scheme not in ("https", "http"):
        raise Review("仅接受 HTTP(S) 作品链接")
    path = parsed.path.removesuffix("/")
    if host in (ZAI, "zaimanhua.com", "www.zaimanhua.com"):
        m = re.fullmatch(r"/(?:details2?|detail)/([1-9][0-9]{0,11})(?:/[\w-]+)?", path)
        if m:
            return f"https://{ZAI}/details/{m[1]}"
    if host == "jjmhw.cc" and re.fullmatch(r"/book/[1-9][0-9]{0,11}", path):
        return "https://" + host + path
    if host in (GUYA, "guya.moe", "danke.moe") and re.fullmatch(
        r"/read/manga/[a-zA-Z0-9_-]{1,180}", path
    ):
        return "https://" + (GUYA if host == "guya.moe" else host) + path + "/"
    if host in ("baozimh.org", "www.baozimh.org"):
        raise Review("旧包子漫画 .org 链接请继续用原 Suwayomi 源，或人工核对新链接")
    raise Review("该站点或路径未接入 Library，请提供受支持的作品页")


def _policy(url, batch=()):
    """Check series and known API routes before invoking the process."""
    parts = urlsplit(url)
    try:
        _access.allowed(url)
        if parts.hostname == ZAI:
            book = parts.path.split("/")[-1]
            _access.allowed(API + "comic/detail?id=" + book)
            if batch:
                _access.allowed("https://images.zaimanhua.com/")
            for row in batch:
                cid = str(row["sourceId"])
                if not cid.isdecimal():
                    raise Review("再漫画章节 ID 异常")
                _access.allowed(
                    API + f"chapter/detail?chapter_id={cid}&comic_id={book}",
                    reserve=False,
                )
        elif parts.hostname == "jjmhw.cc":
            for row in batch:
                path = str(row["sourceId"])
                if not re.fullmatch(r"/chapter/[0-9]+", path):
                    raise Review("JJMHW 章节路径异常")
                _access.allowed("https://jjmhw.cc" + path, reserve=False)
        else:
            slug = parts.path.split("/")[-2]
            base = "https://" + parts.hostname
            _access.allowed(base + "/api/series/" + slug + "/", reserve=False)
            for row in batch:
                group = str(row["sourceId"])
                if not re.fullmatch(r"[A-Za-z0-9_-]+/[0-9]+", group):
                    raise Review("Guya 章节路径异常")
                _access.allowed(
                    base + f"/media/manga/{slug}/chapters/{group}/", reserve=False
                )
    except PermissionError as exc:
        raise Review(str(exc)) from exc


def _run(root, *args, timeout):
    # No shell, cookies or DSH/Studio secrets in the child's environment.
    env = {
        name: os.environ[name]
        for name in ("PATH", "LANG", "SSL_CERT_FILE", "GOMAXPROCS")
        if name in os.environ
    }
    env.update(HOME=str(root), MANGA_DOWNLOADER_NO_UPDATE_CHECK="1")
    try:
        result = subprocess.run(
            [os.environ.get("MANGA_BIN", "manga-downloader"), *args],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            cwd=root,
            env=env,
        )
    except FileNotFoundError as exc:
        raise Review("缺少 manga-downloader v28.2.0") from exc
    except subprocess.TimeoutExpired as exc:
        raise TimeoutError(f"manga-downloader {args[0]} 超时") from exc
    return result.returncode, result.stdout


def _key(number):
    if isinstance(number, bool) or not re.fullmatch(
        r"[0-9]{1,6}(?:\.[0-9]{1,6})?", str(number)
    ):
        raise Review("漫画章号格式不受支持")
    return format(Decimal(str(number)).normalize(), "f")


def _catalog(url, doc):
    if (
        not isinstance(doc, dict)
        or doc.get("grabber") != SITES[urlsplit(url).hostname]
        or not isinstance(doc.get("title"), str)
        or not 0 < len(doc["title"].strip()) <= 300
        or not isinstance(doc.get("chapters"), list)
        or not 0 < len(doc["chapters"]) <= 10000
    ):
        raise Review("漫画目录为空、超限或解析器不符")
    chapters, unnumbered = [], 0
    for ch in doc["chapters"]:
        if not isinstance(ch, dict) or not isinstance(ch.get("title"), str):
            raise Review("漫画目录条目错误")
        if ch.get("unnumbered"):
            unnumbered += 1
            continue
        key = _key(ch.get("number"))
        volume = ch.get("volume") or 0
        if type(volume) is not int or not 0 <= volume <= 9999:
            raise Review("漫画卷号错误")
        chapters.append(
            dict(
                key=key,
                title=ch["title"][:512],
                volume=str(volume or ""),
                sourceId=ch.get("id", ""),
                locked=bool(ch.get("locked")),
            )
        )
    counts = Counter(ch["key"] for ch in chapters)
    # Upstream packer/filename.go rounds {{.Number}} to ONE fractional digit.
    ambiguous = sorted(
        k for k, n in counts.items() if n > 1 or len(k.partition(".")[2]) > 1
    )
    ints = sorted(int(k) for k in counts if k.isdecimal())
    gaps = []
    for a, b in zip(ints, ints[1:]):
        if b - a > 100 or len(gaps) > 1000:
            if b > a + 1:
                gaps.append(f"{a + 1}-{b - 1}")
        else:
            gaps.extend(str(i) for i in range(a + 1, b))
    return dict(
        url=url,
        title=doc["title"].strip(),
        grabber=doc["grabber"],
        chapters=chapters,
        sourceId=url.rstrip("/").split("/")[-1],
        gaps=gaps,
        locked=[c["key"] for c in chapters if c["locked"]],
        ambiguous=ambiguous,
        unnumbered=unnumbered,
        chapterCount=len(doc["chapters"]),
        volumeCount=len({c["volume"] for c in chapters if c["volume"]}),
    )


def _directory(cache, url):
    root = cache / ("md-" + hashlib.sha256(url.encode()).hexdigest()[:24])
    if root.is_symlink():
        raise Review("漫画缓存不能是链接")
    root.mkdir(parents=True, exist_ok=True)
    return root.resolve()


def inspect_source(spec: dict, cache: Path) -> dict:
    url = validate_url(spec["url"])
    root = _directory(cache, url)
    _policy(url)
    code, output = _run(root, "list", "--json", url, timeout=120)
    if code or len(output) > 16 * 1024**2:
        raise RuntimeError(f"manga-downloader list 失败或响应超限，退出码 {code}")
    return _catalog(url, json.loads(output))


def _write_series(root, url, keys, stage):
    config = {
        "defaults": {
            "format": "cbz",
            "series-folder": False,
            "output-dir": stage.name,
            "concurrency": 1,
            "concurrency-pages": 2,
            "retry": 2,
            "filename-template": "ch-{{.Number}}",
        },
        "series": [{"url": url, "chapters": ",".join(keys)}],
    }
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=root, delete=False
    ) as fp:
        yaml.safe_dump(config, fp, allow_unicode=True, sort_keys=False)
    Path(fp.name).replace(root / "series.yaml")


def _batch(root, catalog, rows):
    url = catalog["url"]
    space(root)
    with tempfile.TemporaryDirectory(prefix="incoming-", dir=root) as temp:
        stage = Path(temp)
        keys = [c["key"] for c in rows]
        _write_series(root, url, keys, stage)
        stamp = root / "series.cache.json"
        if stamp.is_symlink():
            raise Review("Library 缓存不能是链接")
        old = stamp.stat() if stamp.exists() else None
        code, _ = _run(root, "library", "series.yaml", timeout=1800)
        current = stamp.stat() if stamp.is_file() else None
        if not current or (
            old
            and (old.st_ino, old.st_mtime_ns) == (current.st_ino, current.st_mtime_ns)
        ):
            raise RuntimeError(f"Library 未更新本次缓存，退出码 {code}")
        # CLI success also covers zero matches. Require a matching current listing and exact files.
        summary = json.loads(stamp.read_bytes())
        stat = summary["series"][url][""]
        if (
            summary.get("version") != 1
            or stat.get("siteTitle", "").strip() != catalog["title"]
        ):
            raise Review("Library 目录版本或作品标题发生变化，请核对来源")
        expected = {f"ch-{key}.cbz" for key in keys}
        if {p.name for p in stage.glob("*.cbz")} - expected:
            raise Review("发现同章多版本或异常文件名，请人工核对")
        missing = []
        for row in rows:
            path = stage / f"ch-{row['key']}.cbz"
            if not path.is_file() or path.is_symlink() or not path.stat().st_size:
                missing.append(row["key"])
                continue
            yield {**row, "path": path}
        if missing or code or stat.get("result") != "ok":
            raise RuntimeError(
                f"Library 下载未完成，退出码 {code}，未产出 {','.join(missing) or '无'}"
            )


def collect(
    spec: dict, cache: Path, done: set[str], chapter: str | None = None, *, catalog=None
):
    """Consume each path before resuming the generator. Checkpoint only after publication."""
    if catalog is None:
        catalog = inspect_source(spec, cache)
    url = validate_url(spec["url"])
    if catalog["url"] != url:
        raise Review("漫画来源与目录不一致")
    wanted = _key(chapter) if chapter is not None else None
    blocked = set(catalog["ambiguous"]) | set(catalog["locked"])
    rows = [c for c in catalog["chapters"] if c["key"] not in blocked]
    if wanted is not None:
        rows = [c for c in rows if c["key"] == wanted]
    if not rows:
        if wanted is None and catalog["locked"]:
            return
        raise Review("所选章节不存在、受限、无编号或有多个版本")
    pending = [row for row in rows if row["key"] not in done]
    root = _directory(cache, url)
    for start in range(0, len(pending), BATCH):
        batch = pending[start : start + BATCH]
        _policy(url, batch)
        yield from _batch(root, catalog, batch)
