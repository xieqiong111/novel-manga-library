"""Read-only validation and atomic, create-only publication."""

import hashlib
import io
import os
import posixpath
import re
import shutil
import tempfile
import unicodedata
import warnings
import zipfile
from pathlib import Path
from urllib.parse import unquote
from xml.etree import ElementTree as ET

from defusedxml.ElementTree import fromstring
from PIL import Image

IMAGE = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".avif", ".bmp"}
MIB = 1024 * 1024


class Review(ValueError):
    """Requires operator input, never retry blindly."""


def component(s):
    part = re.sub(r'[\x00-\x1f/\\:*?"<>|]', "_", str(s)).strip(" .")
    if not part or len(part.encode()) > 200:
        raise Review("文件名为空或过长，请核对作品名")
    return part


def norm(s):
    return "".join(
        c for c in unicodedata.normalize("NFKC", s).casefold() if c.isalnum()
    )


def digest(path):
    with path.open("rb") as fp:
        return hashlib.file_digest(fp, "sha256").hexdigest()


def space(directory, extra=0):
    if (
        shutil.disk_usage(directory).free
        < int(os.getenv("MIN_FREE_MIB", "8192")) * MIB + extra
    ):
        raise OSError("磁盘可用空间不足")


def _epub(z):
    if (
        z.namelist()[0] != "mimetype"
        or z.read("mimetype").strip() != b"application/epub+zip"
    ):
        raise Review("EPUB mimetype 错误")
    root = fromstring(z.read("META-INF/container.xml")).find(".//{*}rootfile")
    opf = root.attrib["full-path"]
    package = fromstring(z.read(opf))
    manifest = {}
    for item in package.findall(".//{*}manifest/{*}item"):
        attrs = item.attrib
        name = posixpath.normpath(
            posixpath.join(posixpath.dirname(opf), unquote(attrs["href"].split("#")[0]))
        )
        if name not in z.namelist() or attrs["id"] in manifest:
            raise Review("EPUB 清单缺件或 ID 重复")
        manifest[attrs["id"]] = name
    spine = [
        manifest[a.attrib["idref"]] for a in package.findall(".//{*}spine/{*}itemref")
    ]
    if not any(
        name.endswith((".ncx", "nav.xhtml", "toc.xhtml")) for name in manifest.values()
    ) and not any(
        "nav" in item.get("properties", "").split()
        for item in package.findall(".//{*}manifest/{*}item")
    ):
        raise Review("EPUB 缺少目录")
    if not spine or len(spine) != len(set(spine)):
        raise Review("EPUB 阅读顺序为空或重复")
    bodies = []
    for name in spine:
        doc = fromstring(z.read(name))
        body = doc.find(".//{*}body")
        if body is None:
            raise Review("EPUB 章节没有正文节点")
        for img in body.findall(".//{*}img"):
            link = unquote(img.get("src", "").split("#")[0])
            if (
                not link
                or posixpath.normpath(posixpath.join(posixpath.dirname(name), link))
                not in z.namelist()
            ):
                raise Review("EPUB 正文引用的插图缺失")
        value = " ".join("".join(body.itertext()).split())
        if value:
            bodies.append(value)
    if not bodies:
        raise Review("空正文")
    return "\n".join(bodies).encode()


def verify(path):
    if (
        path.is_symlink()
        or not path.is_file()
        or not 0 < path.stat().st_size <= 3072 * MIB
    ):
        raise Review("文件不存在或大小异常")
    ext = path.suffix.lower()
    pages = []
    if ext == ".txt":
        if path.stat().st_size > 64 * MIB:
            raise Review("文本过大")
        text = path.read_text("utf-8-sig").strip()
        if not text or "\0" in text:
            raise Review("无效 TXT")
        content = " ".join(text.split()).encode()
    elif ext in (".cbz", ".epub"):
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            if not names or len(names) > 15000 or len(names) != len(set(names)):
                raise Review("归档为空、项目过多或重名")
            if sum(i.file_size for i in z.infolist()) > 4096 * MIB:
                raise Review("解压体积超限")
            for i in z.infolist():
                name = i.filename
                if (
                    name.startswith("/")
                    or ".." in name.split("/")
                    or "\\" in name
                    or i.file_size > 64 * MIB
                    or i.flag_bits & 1
                    or (i.external_attr >> 28) == 10
                ):
                    raise Review("不安全的归档条目")
                if Path(name).suffix.lower() in IMAGE:
                    raw = z.read(i)
                    with warnings.catch_warnings():
                        warnings.simplefilter("error", Image.DecompressionBombWarning)
                        with Image.open(io.BytesIO(raw)) as im:
                            if im.width * im.height > 42_000_000:
                                raise Review("图片尺寸超限")
                            im.verify()
                        with Image.open(io.BytesIO(raw)) as im:
                            im.load()
                    pages.append(hashlib.sha256(raw).digest())
                elif name.lower() == "comicinfo.xml":
                    fromstring(z.read(i))
                elif not i.is_dir():
                    with z.open(i) as fp:
                        while fp.read(MIB):
                            pass
            if ext == ".cbz":
                if not pages or len(pages) != len(set(pages)):
                    raise Review("漫画没有图片或存在完全相同的页面")
                content = b"".join(pages)
            else:
                content = _epub(z)
    else:
        raise Review("未知格式")
    return dict(
        sha256=digest(path),
        fingerprint=hashlib.sha256(content).hexdigest(),
        images=len(pages),
    )


def comic(src, dst, meta, item):
    with zipfile.ZipFile(src) as source, zipfile.ZipFile(dst, "w") as out:
        info = ET.Element("ComicInfo")
        count = 0
        for entry in source.infolist():
            if entry.filename.lower() == "comicinfo.xml":
                info = fromstring(source.read(entry))
            elif Path(entry.filename).suffix.lower() in IMAGE:
                out.writestr(entry.filename, source.read(entry))
                count += 1
        fields = dict(
            Series=meta["title"],
            Title=item.get("title"),
            Number=item["key"],
            Volume=item.get("volume"),
            Writer=meta.get("author"),
            Penciller=meta.get("illustrator"),
            Publisher=meta.get("publisher"),
            Summary=meta.get("summary"),
            Web=meta["url"],
            PageCount=count,
            Tags=", ".join(meta.get("tags") or []),
        )
        for key, value in fields.items():
            if value:
                node = info.find(key)
                if node is None:
                    node = ET.SubElement(info, key)
                node.text = str(value)
        out.writestr(
            "ComicInfo.xml", ET.tostring(info, encoding="utf-8", xml_declaration=True)
        )


def publish(src, root, meta, item, expected, before_link=None):
    """Link a verified file from a hidden staging dir on the same mount. EEXIST never replaces data."""
    ext = src.suffix.lower()
    series = root / component(meta["title"])
    key = component(item["key"])
    stage = root / ".library-staging"
    for d in (stage, series):
        if d.is_symlink():
            raise Review("拒绝符号链接目录")
        d.mkdir(exist_ok=True)
    folder = series
    if ext == ".cbz":
        volume = str(item.get("volume") or "")
        if volume and re.fullmatch(r"\d{1,4}", volume):
            folder = series / f"第{int(volume):02d}卷"
            if folder.is_symlink():
                raise Review("卷目录是符号链接")
            folder.mkdir(exist_ok=True)
        whole, sep, frac = key.partition(".")
        filename = f"第{whole.zfill(3)}{sep}{frac}话.cbz"
    else:
        label = component(item.get("title") or "正文")
        filename = component(f"{label[:36]} [{key}]") + ext
    target = folder / filename
    space(root, src.stat().st_size)
    with tempfile.TemporaryDirectory(dir=stage) as tmp:
        ready = Path(tmp) / ("ready" + ext)
        if ext == ".cbz":
            comic(src, ready, meta, item)
        else:
            shutil.copyfile(src, ready)
        result = verify(ready)
        if result["fingerprint"] != expected:
            raise Review("校验后内容变化")
        with ready.open("rb") as f:
            os.fsync(f.fileno())
        space(root)
        if before_link:
            before_link(target.relative_to(root).as_posix(), result)
        try:
            os.link(ready, target)
        except FileExistsError:
            if target.is_symlink() or digest(target) != result["sha256"]:
                raise Review("同名文件已经存在，未覆盖")
        fd = os.open(folder, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    return target.relative_to(root).as_posix(), result
