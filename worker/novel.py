"""Public, read-only novel sources. All outputs stay in the worker's private cache."""

from __future__ import annotations

import concurrent.futures
import hashlib
import html
import io
import json
import logging
import os
import re
import subprocess
import tempfile
import unicodedata
import zipfile
from pathlib import Path
from urllib.parse import urlencode, urljoin, urlsplit

import bili_index
import novel_repair
from archive import Review, space
from lxml import html as lhtml
from novel_downloader.libs.epub_builder import EpubBuilder, EpubChapter
from novel_downloader.libs.epub_builder.constants import IMAGE_DIR
from novel_downloader.plugins.sites.linovel.fetcher import LinovelFetcher
from novel_downloader.plugins.sites.linovel.parser import LinovelParser
from novel_downloader.plugins.sites.linovel.searcher import LinovelSearcher
from novel_downloader.plugins.sites.lnovel.fetcher import LnovelFetcher
from novel_downloader.plugins.sites.lnovel.parser import LnovelParser
from novel_downloader.plugins.sites.lnovel.searcher import LnovelSearcher
from novel_downloader.plugins.sites.n17k.fetcher import N17kFetcher
from novel_downloader.plugins.sites.n17k.parser import N17kParser
from novel_downloader.plugins.sites.sfacg.fetcher import SfacgFetcher
from novel_downloader.plugins.sites.sfacg.parser import SfacgParser
from novel_downloader.plugins.sites.sfacg.searcher import SfacgSearcher
from novel_downloader.schemas import ParserConfig
from novel_policy import PublicAccess, _get
from novel_sources import check_17k, check_public_body, check_sf, free_index
from PIL import Image

SITES = {
    "lnovel": (LnovelFetcher, LnovelParser, LnovelSearcher),
    "17k": (N17kFetcher, N17kParser, None),
    "linovel": (LinovelFetcher, LinovelParser, LinovelSearcher),
    "sfacg": (SfacgFetcher, SfacgParser, SfacgSearcher),
}
PATTERNS = {
    "lnovel": r"lnovel\.org/books-([1-9][0-9]{0,14})",
    "17k": r"www\.17k\.com/(?:book|list)/([1-9][0-9]{0,14})\.html",
    "linovel": r"www\.linovel\.net/book/([1-9][0-9]{0,14})\.html",
    "sfacg": r"(?:m\.sfacg\.com/[bi]|book\.sfacg\.com/Novel)/([1-9][0-9]{0,14})/?",
    "bilinovel": r"(?:www\.)?(?:linovelib\.com|bilinovel\.(?:com|net))/novel/([1-9][0-9]{0,14})\.html",
}
IMAGES = {
    "lnovel": {"lnovel.org"},
    "17k": {"www.17k.com", "static.17k.com", "cdn.static.17k.com"},
    "linovel": {"www.linovel.net", "rin.linovel.net"},
    "sfacg": {"m.sfacg.com", "rs.sfacg.com", "image.sfacg.com", "img.sfacg.com"},
}
ACCESS_ERROR = re.compile(
    r"本章为VIP章节|本章为付费章节|订阅后(?:可|才)|登录后(?:方可|才可|可)阅读|"
    r"请先登录后阅读|请购买本章|本章内容已被屏蔽|订阅本章后|/ajax/ashx/common\.ashx",
    re.IGNORECASE,
)
log = logging.getLogger(__name__)


def _identity(url):
    if not isinstance(url, str):
        raise Review("需要小说作品地址")
    for site, pattern in PATTERNS.items():
        match = re.fullmatch("https?://" + pattern, url)
        if match:
            return site, match[1]
    raise Review("仅接受支持书源的公开作品详情地址，不接受凭据、查询参数或章节链接")


def validate_url(url: str) -> str:
    site, book = _identity(url)
    if site == "bilinovel":
        return f"https://www.bilinovel.net/novel/{book}.html"
    if site == "lnovel":
        return LnovelFetcher.book_info_url(
            base_url=LnovelFetcher.DEFAULT_BASE_URL, book_id=book
        )
    return SITES[site][0].book_info_url(book_id=book)


def _digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def _norm(value):
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", value).casefold())


_allowed = PublicAccess(
    set.union(*IMAGES.values(), {"www.bilinovel.net"}), max_interval=30
).allowed


def _page(url):
    _allowed(url)
    page = _get(url, 8 << 20).decode("utf-8-sig")
    # Complete public pages may reference passive JS telemetry. Never execute it.
    markers = r"challenge-platform"
    if (
        urlsplit(url).hostname in ("lnovel.org", "www.bilinovel.net")
        and "</html>" in page.lower()
    ):
        markers += r"(?!/scripts/(?:jsd|precursor)/main\.js)"
    if not page.strip() or re.search(
        markers
        + r"|cf-chl-|_cf_chl_opt|challenge-form|<title>Just a moment|<title>验证码",
        page,
        re.IGNORECASE,
    ):
        raise Review("站点没有返回公开内容")
    return page


def _results(site, query):
    if site == "17k":
        return free_index(_page)
    cls = SITES[site][2]
    params = {"op": "search", "keyword": query} if site == "sfacg" else {"kw": query}
    if site == "lnovel":
        params = {"q[name_start]": bili_index.simplified(query)}
    page = _page(cls.SEARCH_URL + "?" + urlencode(params))
    # The upstream HTTP methods swallow access failures. Reuse their parsers
    # after checking the response, so a blocked source is recorded as degraded.
    if site == "sfacg":
        data = json.loads(page)
        if not isinstance(data, dict) or not isinstance(data.get("Novels"), list):
            raise Review("SF 搜索响应格式异常")
    if site == "lnovel" and ("轻小说百科" not in page or "<main" not in page):
        raise Review("轻小说百科检索响应异常")
    return cls(None)._parse_html(page, limit=20)


def search_report(query: str) -> dict:
    q = query.strip()
    if len(q) > 100 or not _norm(q):
        raise Review("需要有效小说标题")
    results = {}
    status = {}
    match_key = _norm(bili_index.simplified(q))
    try:
        records, source = bili_index.lookup()
        status["bilinovel"] = source
        for row in records:
            if match_key not in _norm(bili_index.simplified(row["title"])):
                continue
            bid = row["book_id"]
            url = validate_url(f"https://www.bilinovel.net/novel/{bid}.html")
            results[url] = dict(
                title=row["title"],
                author=row["author"],
                cover=row["cover_url"],
                url=url,
                source="bilinovel",
                sourceId=bid,
                engine="bnp",
                contentStatus="unchecked",
            )
            source["count"] += 1
    except (
        ValueError,
        TypeError,
        OSError,
        KeyError,
        AttributeError,
        RuntimeError,
    ) as exc:
        log.warning("Bili index unavailable (%s)", type(exc).__name__)
        status["bilinovel"] = {
            "mode": "public_index",
            "state": "unavailable",
            "count": 0,
        }
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(SITES)) as pool:
        futures = {s: pool.submit(_results, s, q) for s in SITES}
        for site, future in futures.items():
            source = status[site] = {
                "mode": "free_listing"
                if site == "17k"
                else "prefix"
                if site == "lnovel"
                else "keyword",
                "count": 0,
            }
            try:
                rows = future.result()
            except (
                OSError,
                ValueError,
                RuntimeError,
                TypeError,
                KeyError,
                AttributeError,
                lhtml.etree.LxmlError,
            ) as exc:
                if site == "lnovel" and str(exc) == "lnovel.org HTTP 404":
                    source["state"] = "not_found"
                    continue
                log.warning(
                    "novel search %s unavailable (%s)", site, type(exc).__name__
                )
                source["state"] = (
                    "restricted" if isinstance(exc, PermissionError) else "unavailable"
                )
                continue
            source["state"] = "ok"
            if site == "17k":
                source["indexed"] = len({r["book_id"] for r in rows})
            for row in rows:
                if match_key not in _norm(bili_index.simplified(row["title"])):
                    continue
                book = str(row["book_id"])
                if not re.fullmatch(r"[1-9][0-9]{0,14}", book):
                    continue
                url = validate_url(
                    f"https://lnovel.org/books-{book}"
                    if site == "lnovel"
                    else SITES[site][0].book_info_url(book_id=book)
                )
                if url not in results:
                    source["count"] += 1
                results[url] = {
                    "contentStatus": "unchecked",
                    "url": url,
                    "source": site,
                    "sourceId": book,
                    "engine": "novel",
                    "title": row["title"],
                    "author": "" if row["author"] == "-" else row["author"],
                    "cover": row["cover_url"],
                }

    ranked = sorted(
        results.values(),
        key=lambda x: (
            _norm(bili_index.simplified(x["title"])) != match_key,
            not _norm(bili_index.simplified(x["title"])).startswith(match_key),
            x["source"] not in ("bilinovel", "lnovel"),
            not x["author"],
            not x["cover"],
            x["url"],
        ),
    )
    exact = [r for r in ranked if _norm(bili_index.simplified(r["title"])) == match_key]
    # A single exact match or identical title + author across both sources.
    if len(exact) == 1 or (
        exact
        and _norm(exact[0]["author"])
        and len({_norm(r["author"]) for r in exact}) == 1
    ):
        exact[0]["preferred"] = True
    return {
        "results": ranked[:60],
        "total": len(ranked),
        "sources": status,
        "searchAvailable": any(s["state"] in ("ok", "stale") for s in status.values()),
    }


def search(query: str) -> list[dict]:
    report = search_report(query)
    if not report["searchAvailable"]:
        raise RuntimeError("所有轻小说搜索来源均不可用，请核对各站访问权限")
    return report["results"]


def _bnp(action, url, cache, *args):
    # The external runner performs its own rate-limited requests; never run
    # the indexer or a second Dart process against this origin concurrently.
    if not bili_index.origin.acquire(timeout=12):
        raise RuntimeError("哔哩轻小说正在处理另一项请求，请稍后重试")
    try:
        _allowed(url)
        return _invoke_bnp(action, url, cache, *args)
    finally:
        bili_index.origin.release()


def _invoke_bnp(action, url, cache, *args):
    cache.mkdir(exist_ok=True, parents=True)
    cmd = [
        os.environ.get("LN_DART_BINARY", "/opt/bnp/bnp_headless"),
        action,
        "--source",
        "bilinovel",
        "--allowed-sources",
        "bilinovel",
        "--require-public-sources",
        "--url",
        url,
        *args,
    ]
    result = subprocess.run(
        cmd,
        check=False,
        stdin=subprocess.DEVNULL,
        cwd=cache,
        timeout=3600,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env={"PATH": os.defpath, "HOME": str(cache.resolve()), "LANG": "C.UTF-8"},
    )
    lines = result.stdout.splitlines()
    last = json.loads(lines[-1]) if lines else {}
    if (
        result.returncode
        or last.get("type") != "result"
        or last.get("command") != action
        or last.get("ok") is not True
    ):
        raise RuntimeError(f"bnp {action} 失败，检查源站状态和 Dart 引擎")
    return last["data"]


def _catalog(spec, cache):
    url = validate_url(spec["url"])
    site, book = _identity(url)
    engine = "bnp" if site == "bilinovel" else "novel"
    if spec.get("engine", engine) != engine:
        raise Review("书源与下载引擎不一致")
    if engine == "bnp":
        if (
            _allowed(f"https://www.bilinovel.net/novel/{book}/catalog", reserve=False)
            > 4
        ):
            raise Review("书源要求的间隔超出 Dart 内置限速")
        data = _bnp("volumes", url, cache)
        info = data["novel"]
        volumes = data["volumes"]
        novel_repair.plans(volumes, book)
        meta = {
            "title": info["title"],
            "author": info["author"],
            "status": info["status"],
            "cover": info.get("coverUrl"),
            "publisher": info.get("publisher"),
            "aliases": [info["alias"]] if info.get("alias") else [],
            "tags": info.get("tags") or [],
            "description": info.get("description"),
        }
    else:
        fetcher, parser, _ = SITES[site]
        pages = [_page(url)]
        if site in ("sfacg", "17k"):
            pages.append(_page(fetcher.book_catalog_url(book_id=book)))
        info = parser(ParserConfig(cache_dir=str(cache))).parse_book_info(pages)
        if not info:
            raise Review("书源目录缺失或页面解析失败")
        if site == "lnovel":
            if not info.get("book_name") or not info.get("author"):
                raise Review("轻小说百科书目不完整")
            if lhtml.fromstring(pages[0]).xpath(
                '//*[@id="volumes"]//*[contains(@class,"list-group")]//*[contains(@class,"disabled") or @aria-disabled="true"]'
            ):
                raise Review("目录含未公开章节")
        if site == "17k":
            check_17k(info, pages, book)
        if site == "sfacg":
            check_sf(info["volumes"], pages[1])
        volumes = info["volumes"]
        meta = {
            "title": info["book_name"],
            "author": info["author"],
            "status": info.get("serial_status"),
            "cover": info["cover_url"],
            "tags": info.get("tags", []),
            "description": info["summary"],
        }
    if not _norm(meta["title"]) or not volumes:
        raise Review("书名或卷目录为空")
    entries = []
    gaps = []
    seen = {}
    locked = []
    empty = []
    unlinked = []
    navigation = []
    total_missing = 0
    for number, vol in enumerate(volumes, 1):
        name = vol.get("volume_name") or vol.get("name") or f"第{number}卷"
        items = []
        unavailable = 0
        missing = 0
        for row in vol["chapters"]:
            label = row.get("title") or row.get("name")
            if engine == "bnp" and label and not row.get("url"):
                if row.get("nextPublic"):
                    items.append(
                        dict(
                            key="nav-" + _digest(row["nextPublic"] + label)[:20],
                            title=label,
                            nextPublic=row["nextPublic"],
                            url=None,
                        )
                    )
                    navigation.append(
                        dict(
                            volume=str(number), title=label, state="verify_on_download"
                        )
                    )
                    total_missing += 1
                else:
                    missing += 1
                continue
            if not label or not row.get("url"):
                raise Review(f"第{number}卷存在未公开、缺名或缺链接的章节")
            if engine == "bnp":
                link = row["url"]
                if not re.fullmatch(
                    rf"https://www\.bilinovel\.net/novel/{book}/[0-9]+\.html", link
                ):
                    raise Review("哔哩轻小说目录含非公开章节地址")
                chapter_id = link.rsplit("/", 1)[1].split(".")[0]
            else:
                chapter_id = row["chapterId"]
                if not re.fullmatch(r"[0-9]{1,16}", chapter_id):
                    raise Review("无效章节 ID")
                if site == "lnovel":
                    link = fetcher.chapter_url(
                        base_url=fetcher.DEFAULT_BASE_URL,
                        book_id=book,
                        chapter_id=chapter_id,
                    )
                else:
                    link = fetcher.chapter_url(book_id=book, chapter_id=chapter_id)
                if urljoin(url, row["url"]).split("?")[0].rstrip("/") != link.rstrip(
                    "/"
                ):
                    raise Review("章节地址与作品不匹配")
            if chapter_id in seen:
                if seen[chapter_id] == (number, label) and engine == "novel":
                    continue
                raise Review("重复章节 ID 或卷目录冲突")
            seen[chapter_id] = (number, label)
            if not row.get("accessible", True):
                unavailable += 1
                continue
            items.append({"key": "c" + chapter_id, "title": label, "url": link})
        if missing:
            unlinked.append(dict(volume=str(number), count=missing))
            total_missing += missing
            continue
        if unavailable:
            locked.append({"volume": str(number), "count": unavailable})
        if not items and unavailable:
            continue
        if not items and site in ("sfacg", "bilinovel"):
            empty.append(str(number))
            continue
        if not items:
            raise Review(f"第{number}卷缺少章节")
        previous = None
        for item in items:
            match = re.match(
                r"^第\s*([0-9]{1,6})\s*[章节話话]",
                unicodedata.normalize("NFKC", item["title"]),
            )
            if match:
                current = int(match[1])
                if previous is not None and current > previous + 1:
                    gaps.append(
                        {
                            "volume": str(number),
                            "start": previous + 1,
                            "end": current - 1,
                        }
                    )
                previous = current
        fingerprint = _digest(json.dumps([_norm(i["title"]) for i in items]))[:16]
        entries.append(
            {
                "lockedCount": unavailable,
                "key": f"v{number}-{len(items)}-{fingerprint}",
                "volume": str(number),
                "title": name,
                "cover": vol.get("volume_cover") or vol.get("cover") or meta["cover"],
                "items": items,
            }
        )
    if engine == "bnp" and not entries:
        raise Review("哔哩轻小说没有链接完整的卷")
    return dict(
        meta,
        url=url,
        source=site,
        sourceId=book,
        engine=engine,
        chapters=entries,
        volumeCount=len(volumes),
        locked=locked,
        emptyVolumes=empty,
        candidateCount=sum(len(e["items"]) for e in entries),
        contentStatus="unchecked",
        catalogComplete=not (gaps or locked or empty or unlinked or navigation),
        navigation=navigation,
        chapterCount=len(seen) + total_missing,
        unlinked=unlinked,
        gaps=gaps,
    )


def inspect_source(spec: dict, cache: Path) -> dict:
    try:
        return _catalog(spec, Path(cache))
    except PermissionError as exc:
        raise Review(str(exc)) from exc


def _cached(cache, name, make):
    cache.mkdir(parents=True, exist_ok=True)
    path = cache / name
    if not path.exists():
        space(cache)
        data = make()
        with tempfile.NamedTemporaryFile(dir=cache, delete=False) as f:
            f.write(data)
        Path(f.name).replace(path)
    return path


def _image(meta, cache, url):
    url = urljoin(meta["url"], url)
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc not in IMAGES[meta["source"]]:
        raise Review("图片主机不在白名单")

    def load():
        _allowed(url)
        data = _get(url, 16 << 20)
        with Image.open(io.BytesIO(data)) as im:
            if im.width * im.height > 32000000 or im.format not in (
                "PNG",
                "JPEG",
                "GIF",
                "WEBP",
            ):
                raise Review("封面或插图格式无效")
            im.verify()
        return data

    return _cached(cache, _digest(url) + ".image", load)


def _clean(text):
    if ACCESS_ERROR.search(text):
        raise Review("未公开的正文不能打包")
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\u200b\ufeff]", "", text)
    return "\n".join(line.strip() for line in text.splitlines() if line.strip())


def _download_chapter(meta, cache, item):
    def fetch():
        raw = _page(item["url"])
        if ACCESS_ERROR.search(raw):
            raise Review("此章未公开")
        parser = SITES[meta["source"]][1](ParserConfig(cache_dir=str(cache)))
        ch = parser.parse_chapter_content([raw], item["key"][1:])
        if not ch or ch["extra"].get("vip"):
            raise Review("缺少正文 " + item["key"])
        check_public_body(ch)
        ch["content"] = _clean(ch["content"])
        if not ch["content"] and not ch["extra"].get("resources"):
            raise Review("空章节 " + item["key"])
        return json.dumps(ch, ensure_ascii=False).encode()

    name = _digest(item["url"] + "\n" + item["title"]) + ".json"
    ch = json.loads(_cached(cache, name, fetch).read_bytes())
    check_public_body(ch)
    return ch


def _export(meta, entry, cache, output, fmt, *, add_title=False, cancelled=None):
    title = meta["title"] + " " + entry["title"]
    if fmt == "epub":
        try:
            cover = _image(meta, cache, entry["cover"]) if entry["cover"] else None
        except RuntimeError as exc:
            if meta["source"] != "lnovel" or str(exc) != "lnovel.org HTTP 404":
                raise
            log.warning("lnovel cover missing, exporting without cover")
            entry["coverMissing"] = True
            cover = None
        builder = EpubBuilder(
            title=title,
            author=meta["author"],
            description=meta["description"],
            subject=meta["tags"],
            cover_path=cover,
            uid=_digest(meta["url"] + entry["key"]),
        )
        if cover and not builder.images:
            raise Review("封面格式不可导出")
    contents, hashes = [], set()
    for item in entry["items"]:
        if cancelled and cancelled():
            raise BrokenPipeError("已取消网页下载")
        ch = _download_chapter(meta, cache, item)
        resources = ch["extra"].get("resources", [])
        if ch["content"]:
            digest = _digest(ch["content"])
            if digest in hashes:
                raise Review("发现重复正文，请人工核对 " + item["key"])
            hashes.add(digest)
        if fmt == "txt":
            if not ch["content"]:
                raise Review("纯图片章节需导出 EPUB")
            contents.extend([item["title"], ch["content"]])
            continue
        lines = [f"<p>{html.escape(s)}</p>" for s in ch["content"].splitlines()]
        for image in reversed(resources):
            if image["type"] != "image" or not image.get("url"):
                raise Review("不支持的正文资源")
            path = _image(meta, cache, image["url"])
            name = builder.add_image(path)
            if not name:
                raise Review("插图无法嵌入")
            lines.insert(
                image.get("paragraph_index", len(lines)),
                f'<p><img src="../{IMAGE_DIR}/{name}" alt="插图" /></p>',
            )
        if add_title:
            lines.insert(0, f"<h2>{html.escape(item['title'])}</h2>")
        builder.add_chapter(
            EpubChapter(
                item["key"], item["key"] + ".xhtml", item["title"], "\n".join(lines)
            )
        )
    if fmt == "txt":
        output.write_text("\n\n".join(contents) + "\n", encoding="utf-8")
    else:
        builder.export(output)


def _resolve_links(meta, entry, cache):
    todo = [c for c in entry["items"] if c.get("nextPublic") and not c.get("url")]
    if not todo:
        return
    occupied = {c["url"] for v in meta["chapters"] for c in v["items"] if c.get("url")}
    if not bili_index.origin.acquire(timeout=12):
        raise RuntimeError("哔哩轻小说正在处理另一项请求")
    try:
        for item in todo:
            link = novel_repair.resolve(meta["sourceId"], item, occupied, _page)
            occupied.add(link)
            item["url"] = link
    except (Review, RuntimeError) as exc:
        if isinstance(exc, RuntimeError) and str(exc) not in (
            "www.bilinovel.net HTTP 404",
            "www.bilinovel.net HTTP 410",
        ):
            raise
        try:
            record = novel_repair.backup(meta, entry, cache)
        except Exception as fallback:
            raise Review(
                f"同源导航失败：{exc}。跨源补章未通过：{type(fallback).__name__}"
            ) from fallback
        raise Review(
            "已在缓存隔离生成百科补章，未混入原卷。请核对 "
            + "lnovel:"
            + record["sourceId"]
            + " 卷"
            + record["volume"]
            + " "
            + ",".join(record["chapters"])
        ) from exc
    finally:
        bili_index.origin.release()


def _pack(meta, entry, directory, fmt):
    for item in entry["items"]:
        if not item.get("url"):
            raise Review("缺链接章节未核实")
        _allowed(item["url"], reserve=False)
    result = _bnp(
        "pack",
        meta["url"],
        directory,
        "--output-dir",
        str(directory),
        "--volumes",
        entry["volume"],
        "--add-chapter-title",
    )
    if len(result["artifacts"]) != 1 or result["novel"]["title"] != meta["title"]:
        raise Review("哔哩轻小说作品信息变更")
    artifact = result["artifacts"][0]
    path = Path(artifact["path"]).resolve()
    if (
        not path.is_relative_to(directory)
        or path.suffix != ".epub"
        or artifact["chapters"] != len(entry["items"])
    ):
        raise Review("哔哩轻小说产物与目录不一致")
    contents, hashes = [], set()
    with zipfile.ZipFile(path) as archive:
        names = sorted(
            n
            for n in archive.namelist()
            if re.fullmatch(r"OEBPS/chapter[0-9]+\.xhtml", n)
        )
        if len(names) != len(entry["items"]):
            raise Review("EPUB 章节数量不足")
        for name, item in zip(names, entry["items"], strict=True):
            if archive.getinfo(name).file_size > 8 << 20:
                raise Review("EPUB 单章超出上限")
            tree = lhtml.fromstring(
                archive.read(name).decode("utf-8-sig").split("?>", 1)[-1]
            )
            if tree.findtext(".//title") != item["title"]:
                raise Review("哔哩轻小说章节目录已变更")
            for node in tree.xpath('//div[@class="chapter-title"]'):
                node.drop_tree()
            body = _clean("\n".join(tree.xpath("//body//text()")))
            check_public_body({"content": body, "extra": {}})
            if not body and (fmt == "txt" or not tree.xpath("//body//img[@src]")):
                raise Review("章节缺少正文")
            for img in tree.xpath("//body//img"):
                src = img.get("src", "")
                if (
                    not re.fullmatch(r"images/[a-zA-Z0-9._-]+", src)
                    or f"OEBPS/{src}" not in archive.namelist()
                ):
                    raise Review("哔哩轻小说插图未正确嵌入")
            if body:
                digest = _digest(body)
                if digest in hashes:
                    raise Review("哔哩轻小说重复正文，请核对")
                hashes.add(digest)
            contents.extend([item["title"], body])
    if fmt == "txt":
        path = directory / "volume.txt"
        path.write_text("\n\n".join(contents) + "\n", encoding="utf-8")
    return path


def collect(
    spec: dict, cache: Path, done: set[str], chapter: str | None = None, *, catalog=None
):
    fmt = spec.get("format", "epub")
    if fmt not in ("epub", "txt"):
        raise Review("小说仅支持 epub / txt")
    meta = catalog if catalog is not None else inspect_source(spec, cache)
    if meta["url"] != validate_url(spec["url"]) or meta["engine"] != spec.get(
        "engine", meta["engine"]
    ):
        raise Review("作品链接与目录不一致")
    directory = Path(cache).resolve() / _digest(meta["url"])
    directory.mkdir(exist_ok=True, parents=True)
    entries = meta["chapters"]
    # Do not turn a partial/temporarily truncated index into a new edition.
    if chapter is None:
        if meta.get("unlinked"):
            raise Review("哔哩轻小说部分卷缺链接，请按原卷号选择完整卷")
        if meta.get("locked") or meta.get("emptyVolumes"):
            raise Review(
                "目录含锁定章节或空卷，整书已停止；可单独选择公开章节或完整分卷"
            )
        snapshot = directory / "chapter-ids.json"
        ids = {c["key"] for v in entries for c in v["items"]}
        if snapshot.exists() and set(json.loads(snapshot.read_text())) - ids:
            raise Review("书源目录缺少此前收录的章节，请核对书源")
        if meta["gaps"]:
            raise Review("目录存在跳章，请核对分卷诊断")
        with tempfile.NamedTemporaryFile(dir=directory, delete=False, mode="w") as f:
            json.dump(sorted(ids), f)
        Path(f.name).replace(snapshot)
    if chapter is not None:
        selected = [v for v in entries if chapter in (v["key"], v["volume"])]
        if not selected and meta["engine"] == "novel":
            selected = [
                dict(v, key=item["key"], title=item["title"], items=[item])
                for v in entries
                for item in v["items"]
                if item["key"] == chapter
            ]
        if not selected and any(
            v["volume"] == chapter for v in meta.get("unlinked", [])
        ):
            raise Review("所选分卷存在缺链接章节，未尝试下载")
        if not selected:
            raise Review("章节不存在，哔哩轻小说引擎仅支持分卷")
        entries = selected
    for entry in entries:
        if not entry["key"].startswith("c") and entry.get("lockedCount"):
            raise Review("所选卷有锁定章节，请选择公开单章")
        if not entry["key"].startswith("c") and any(
            g["volume"] == entry["volume"] for g in meta["gaps"]
        ):
            raise Review("所选卷存在跳章，请先核对")
        if entry["key"] in done:
            continue
        # The consumer must copy the checked artifact before resuming this iterator.
        space(directory)
        with tempfile.TemporaryDirectory(dir=directory) as tmp:
            if meta["engine"] == "bnp":
                _resolve_links(meta, entry, directory)
                path = _pack(meta, entry, Path(tmp), fmt)
            else:
                path = Path(tmp) / ("volume." + fmt)
                _export(meta, entry, directory, path, fmt)
            yield {
                "key": entry["key"],
                "path": path,
                "coverMissing": entry.get("coverMissing", False),
                "volume": entry["volume"],
                "title": entry["title"],
                "chapterTitles": [i["title"] for i in entry["items"]],
            }
