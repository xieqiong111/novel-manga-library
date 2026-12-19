"""Bounded public GET and per-origin robots policy shared by source adapters."""

import threading
import time
from urllib.parse import urlsplit

import requests
from protego import Protego

AGENT = "NovelMangaLibrary/1.0"


def _get(url, limit, robots=False):
    try:
        with requests.Session() as session:
            session.trust_env = (
                False  # disable .netrc, implicit proxies and credentials
            )
            with session.get(
                url,
                headers={"User-Agent": AGENT},
                stream=True,
                timeout=(5, 12),
                allow_redirects=False,
            ) as r:
                if robots and r.status_code in (404, 410):
                    return b""
                if r.status_code != 200:
                    raise RuntimeError(f"{urlsplit(url).hostname} HTTP {r.status_code}")
                buf = bytearray()
                for block in r.iter_content(65536):
                    buf.extend(block)
                    if len(buf) > limit:
                        raise ValueError("书源响应超过允许大小")
                return bytes(buf)
    except requests.RequestException as exc:
        raise RuntimeError(f"{urlsplit(url).hostname} 网络请求失败") from exc


class PublicAccess:
    def __init__(self, hosts, *, max_interval=None):
        self.max_interval = max_interval
        self.policies = {}
        self.last = {}
        self.locks = {h: threading.Lock() for h in hosts}

    def allowed(self, url, *, reserve=True):
        parts = urlsplit(url)
        host = parts.netloc
        if parts.scheme != "https" or host not in self.locks or "\\" in url:
            raise ValueError("非白名单书源")
        with self.locks[host]:
            now = time.monotonic()
            if host not in self.policies or now >= self.policies[host][0]:
                rules = _get(f"https://{host}/robots.txt", 512000, True).decode(
                    "utf-8-sig"
                )
                if "<html" in rules.lower() and not (
                    host == "m.sfacg.com"
                    and "<title>糟糕,页面找不到了</title>" in rules
                ):
                    raise RuntimeError(f"{host} robots.txt 无法识别")
                self.policies[host] = (now + 1800, Protego.parse(rules))
                self.last[host] = time.monotonic()
            policy = self.policies[host][1]
            if not policy.can_fetch(url, AGENT):
                raise PermissionError(f"{host} robots.txt 禁止访问此路径")
            interval = max(4, policy.crawl_delay(AGENT) or 0)
            rate = policy.request_rate(AGENT)
            if rate:
                interval = max(interval, rate.seconds / max(rate.requests, 1))
            if (
                reserve
                and self.max_interval is not None
                and interval > self.max_interval
            ):
                raise PermissionError(f"{host} 站点访问间隔过长，已停止自动请求")
            if reserve:
                time.sleep(max(0, self.last.get(host, 0) + interval - time.monotonic()))
                self.last[host] = time.monotonic()
            return interval
