"""只允许下载教师题干或选项中明确给出的静态附件，不解析脚本或拼接网盘地址。"""

import hashlib
import json
import re
from pathlib import Path
from urllib.parse import urlsplit

import requests

from .client import _open_download, sanitize_filename, validate_https_url

_LIMIT = 20 * 1024 * 1024
_OLE = bytes.fromhex("d0cf11e0a1b11ae1")
_FORMATS = {".pdf": b"%PDF-", ".doc": _OLE, ".xls": _OLE, ".ppt": _OLE,
            ".docx": b"PK\x03\x04", ".xlsx": b"PK\x03\x04", ".pptx": b"PK\x03\x04",
            ".zip": b"PK\x03\x04", ".png": b"\x89PNG\r\n\x1a\n", ".jpg": b"\xff\xd8\xff",
            ".jpeg": b"\xff\xd8\xff"}


def _direct(url):
    """只接受超星文件服务的 HTTPS 下载路径，拒绝自定义端口与片段。"""
    try:
        parsed = urlsplit(validate_https_url(url, allowed_domains=("cldisk.com",)))
    except (RuntimeError, ValueError):
        return False
    return (parsed.netloc == "d0.cldisk.com" and not parsed.fragment
            and bool(re.fullmatch(r"/download/[a-zA-Z0-9_-]+", parsed.path)))


def collect(node, number, entries):
    """保留可识别的文件名。iframe 只读元数据，不执行嵌入页面。"""
    from .questions import clean
    for tag in node.select("a[href], a[download], iframe.attach-iframe"):
        names = [v for v in (tag.get("filename"), tag.get("download"), tag.get("title"),
                             tag.get_text(" ", strip=True)) if v]
        name = next((v for v in names if Path(v.strip()).suffix.lower() in _FORMATS),
                    names[0] if names else "")
        name = sanitize_filename(clean(name), "未命名附件")
        suffix = Path(name).suffix.lower()
        if tag.name == "a" and suffix not in _FORMATS and not tag.has_attr("download"):
            continue
        url = tag.get("href" if tag.name == "a" else "src", "")
        if url.startswith("//"):
            url = "https:" + url
        if (suffix not in _FORMATS or not _direct(url) or tag.has_attr("disabled")
                or tag.get("aria-disabled") == "true" or "disabled" in tag.get("class", [])):
            url = ""
        entry = (number, name, url)
        if entry not in entries:
            entries.append(entry)


def describe(entries, course, title):
    """引用绑定班级、标题、题号、名称与文件路径。临时签名和链接不进返回值。"""
    items = []
    for number, name, url in entries:
        item = {"question": number, "name": name, "downloadable": bool(url)}
        if url:
            identity = [course.get("courseid"), course["clazzid"], title, number, name, urlsplit(url).path]
            item["ref"] = hashlib.sha256(json.dumps(identity).encode()).hexdigest()[:24]
        else:
            item["reason"] = "没有受支持的静态文件直链"
        items.append(item)
    return items


def save_one(items, entries, ref, directory):
    """重新核对引用后只取一个附件，完整校验通过后才创建文件。"""
    from .questions import PreviewError
    matches = [(name, url) for item, (_, name, url) in zip(items, entries)
               if ref and item.get("ref") == ref]
    if len(matches) != 1:
        raise PreviewError("附件不存在、不可下载或已变化，请重新预览。")
    name, url = matches[0]
    suffix = Path(name).suffix.lower()
    if not _direct(url) or suffix not in _FORMATS:
        raise PreviewError("不支持该附件。")
    try:
        with requests.Session() as session:
            session.trust_env = False
            with session.get(url, stream=True, timeout=30, allow_redirects=False,
                             headers={"Accept-Encoding": "identity",
                                      "Referer": "https://mooc1.chaoxing.com/"}) as r:
                if r.status_code != 200:
                    raise PreviewError(f"附件请求返回 HTTP {r.status_code}，已停止，不跟随跳转或重试。")
                if (re.search("html|json|xml", r.headers.get("Content-Type", ""), re.I)
                        or r.headers.get("Content-Encoding", "identity").lower() != "identity"):
                    raise PreviewError("附件响应异常或需要验证，已停止。")
                size = r.headers.get("Content-Length")
                if size is not None and not 0 < int(size) <= _LIMIT:
                    raise PreviewError("附件大小异常或超过 20 MiB。")
                data = bytearray()
                for chunk in r.iter_content(65536):
                    if len(data) + len(chunk) > _LIMIT:
                        raise PreviewError("附件超过 20 MiB。")
                    data.extend(chunk)
                if size is not None and len(data) != int(size):
                    raise PreviewError("附件不完整。")
    except (requests.RequestException, ValueError):
        raise PreviewError("读取附件失败，已停止。") from None
    if not data.startswith(_FORMATS[suffix]):
        raise PreviewError("文件头与附件类型不符。")
    Path(directory).mkdir(parents=True, exist_ok=True)
    with _open_download(str(directory), name) as out:
        try:
            out.write(data)
            out.flush()
        except OSError:
            out.close()
            Path(out.name).unlink(missing_ok=True)
            raise
    return {"name": Path(out.name).name, "path": out.name, "bytes": len(data)}
