"""Small site-specific checks around the pinned upstream parsers."""

import re
import threading
import time
from urllib.parse import urlsplit

from archive import Review
from lxml import html

# Public free light-novel listings, never the prohibited search.17k.com host.
LISTINGS = (
    "https://www.17k.com/all/book/2_30_0_0_0_4_1__1.html",
    "https://www.17k.com/all/book/2_30_0_1_0_6_1__1.html",
)
_cache = {}
_lock = threading.Lock()


def secure_cover(url):
    parts = urlsplit(url)
    if parts.netloc in {"static.17k.com", "cdn.static.17k.com"} and parts.scheme in (
        "",
        "http",
    ):
        return parts._replace(scheme="https").geturl()
    return url


def listing_rows(raw):
    tree = html.fromstring(raw)
    rows = []
    if "轻小说" not in (tree.findtext(".//title") or ""):
        raise Review("17K 分类响应异常")
    for row in tree.xpath('//tr[td[@class="td3"]]'):
        links = row.xpath('./td[@class="td3"]//a[@href]')
        if not links:
            continue
        a = links[0]
        match = re.fullmatch(
            r"(?:https?:)?//www\.17k\.com/book/([1-9]\d{0,14})\.html", a.get("href")
        )
        title = a.text_content().strip()
        if not match or not title:
            continue
        rows.append(
            dict(
                book_id=match[1],
                title=title,
                author=row.xpath('string(.//li[@class="zz"]/a)').strip(),
                cover_url=secure_cover(row.xpath("string(.//dt//img/@src)")),
            )
        )
    if not rows:
        raise Review("17K 分类内容缺失")
    return rows


def free_index(page):
    rows = []
    with _lock:
        for url in LISTINGS:
            until, data = _cache.get(url, (0, []))
            if time.monotonic() >= until:
                try:
                    data = listing_rows(page(url))
                except (OSError, RuntimeError, ValueError, html.etree.LxmlError):
                    continue
                _cache[url] = time.monotonic() + 21600, data
            rows.extend(data)
    if not rows:
        raise Review("17K 公开分类暂不可用")
    return rows


def check_17k(info, pages, book):
    # Unsigned books use class="Info " instead of the parser's "Info Sign".
    detail, catalog = map(html.fromstring, pages)
    names = [
        info.get("book_name"),
        detail.xpath('string(//h1/a[@href="/list/' + book + '.html"])'),
        catalog.xpath('string(//h1[@class="Title"])'),
    ]
    names = {s.strip() for s in names if s and s.strip()}
    if len(names) != 1:
        raise Review("17K 书名与目录不一致或缺失")
    info["book_name"] = names.pop()
    info["cover_url"] = secure_cover(info["cover_url"])
    nodes = catalog.xpath('//dl[@class="Volume"]')
    volumes = info["volumes"]
    if len(nodes) != len(volumes):
        raise Review("17K 目录存在空卷或缺少章节链接")
    for node, vol in zip(nodes, volumes, strict=True):
        links = node.xpath("./dd/a")
        if len(links) != len(vol["chapters"]):
            raise Review("17K 章节链接缺失")
        for a, ch in zip(links, vol["chapters"], strict=True):
            if a.xpath(
                'descendant-or-self::*[contains(@class,"vip") or contains(@class,"lock")]'
            ):
                ch["accessible"] = False


def check_sf(volumes, raw):
    # The upstream parser retains the chapter URL but discards lock icons.
    headings = html.fromstring(raw).xpath('//div[@class="mulu"]')
    if len(headings) != len(volumes):
        raise Review("SF 卷目录结构变更")
    for heading, vol in zip(headings, volumes, strict=True):
        body = heading.getnext()
        lists = body.xpath('.//ul[@class="mulu_list"]') if body is not None else []
        if len(lists) != 1:
            raise Review("SF 卷目录缺失")
        links = lists[0].xpath("./a")
        if len(links) != len(vol["chapters"]) or lists[0].xpath("./li"):
            raise Review("SF 目录存在无法解析的链接")
        for a, ch in zip(links, vol["chapters"], strict=True):
            if a.xpath(
                'descendant-or-self::*[contains(@class,"lock") or contains(@class,"vip")]'
            ):
                ch["accessible"] = False


def check_public_body(ch):
    text = re.sub(r"\s+", "", ch["content"])
    resources = ch["extra"].get("resources", [])
    if re.search(
        r"(下载|打开|请使用|安装).{0,12}(?:APP|客户端).{0,22}(阅读|查看|解锁)|(?:仅限|仅支持).{0,12}(?:APP|客户端)|VIP章节[,，]余下还有",
        text,
        re.I,
    ) or any(
        urlsplit(r.get("url") or "").path.lower().endswith("/qrcode.png")
        for r in resources
    ):
        raise Review("站点只提供客户端提示或预览，未获取公开正文")
