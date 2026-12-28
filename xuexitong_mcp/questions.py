"""作业题目预览，题图地址只在本模块内使用。"""

import re
from urllib.parse import urljoin, urlsplit

import requests
from bs4 import BeautifulSoup


class PreviewError(Exception):
    """可直接展示的查题错误，不含地址或响应正文。"""


def clean(value):
    """移除控制字符、链接与签名参数。"""
    value = re.sub(r"[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]", " ", value)
    return re.sub(r"(?i)(?:https?:)?//\S+|\b(?:enc|token|cookie|uid|cpi|password)=\S+", "[已省略]", value).strip()


def visible_page(html):
    """先移除隐藏的验证模板，供题目预览和作业看板共同识别验证页。"""
    soup = BeautifulSoup(html, "html.parser")
    for node in soup.find_all(True):
        if node.decomposed or not node.attrs:
            continue
        classes = node.get("class", [])
        if (node.has_attr("hidden") or node.has_attr("contenteditable")
                or node.get("aria-hidden") == "true"
                or re.search(r"display\s*:\s*none|visibility\s*:\s*hidden", node.get("style", ""), re.I)
                or set(classes).intersection({"hidden", "hide", "d-none"})):
            node.decompose()
    return soup


def needs_verification(soup):
    """检查可见验证面板和提示文字。"""
    if soup.select_one(".verify-mask, #captcha, .captcha, #captchaDiv, iframe[src*='antispiderShowVerify']"):
        return True
    text = soup.get_text()
    return bool(re.search(r"人机验证|访问过于频繁|请完成验证|请输入验证码|请滑动滑块|安全验证|9010.{0,80}验证码",
                          re.sub(r"\s+", "", text)))


def parse_questions(html, attachments=None):
    """只收集可见题干和选项，图片按出现顺序编号。"""
    soup = visible_page(html)
    if needs_verification(soup) or (soup.title and re.search(r"验证|登录", soup.title.get_text())):
        raise PreviewError("需要登录、验证或访问受限，已停止。")

    for node in soup.find_all(True):
        if node.decomposed or node.attrs is None:
            continue
        classes = node.get("class", [])
        # aiArea 和 aiAreaContent 也包裹已交作业的教师题干。
        is_attachment = node.name == "iframe" and "attach-iframe" in classes
        if ((node.name == "iframe" and not is_attachment)
                or node.name in {"script", "style", "template", "noscript", "input", "textarea",
                                 "select", "button", "svg", "object", "embed"}
                or any(re.search("answer|analysis|score|explain|feedback|draft|editor|eidtDiv|aiArea", k, re.I)
                       for k in classes if k not in ("aiArea", "aiAreaContent"))):
            node.decompose()
        elif is_attachment:
            node.clear()

    sources = []

    def content(node):
        if node is None:
            return ""
        for img in node.find_all("img"):
            sources.append(img.get("data-original") or img.get("data-src") or img.get("src", ""))
            img.replace_with(f"[图{len(sources)}]")
        return clean(node.get_text(" ", strip=True))

    blocks = soup.select(".questionLi, .question-item") or soup.select(".mark_name, .question-title")
    items = []
    for number, block in enumerate(blocks, 1):
        stem = block.select_one(".qtContent") or block.select_one(
            ".mark_name, .question-title, .Zy_TItle, .questionStem, .stem")
        if stem is None and set(block.get("class", [])) & {"mark_name", "question-title"}:
            stem = block
        choices = block.select(".num_option, .option-content, .optionContent")
        if attachments is not None:
            from .attachments import collect
            for part in [stem, *choices]:
                if part is not None:
                    collect(part, number, attachments)
        text = content(stem)
        options = [content(opt) for opt in choices]
        items.append({"number": number, "stem": text, "options": options})
    return items, sources


_MIB = 1024 * 1024
_HOSTS = {"p.ananas.chaoxing.com", "p.chaoxing.com", "image.chaoxing.com"}


def picture_id(url):
    """限制静态域和路径，返回 star3 或 star4 路径中的图片编号。"""
    if len(url) > 4096 or re.search(r"[\s\\#]", url):
        return None
    try:
        u = urlsplit(url)
    except ValueError:
        return None
    if u.scheme != "https" or u.netloc not in _HOSTS:
        return None
    size = r"(?:origin|original|\d+(?:_\d+)?)"
    ext = r"(?:\.(?:png|jpe?g))?"
    match = (re.fullmatch(r"/star\d?/" + size + r"/([\w-]{8,128})" + ext, u.path, re.ASCII)
             or re.fullmatch(r"/star4/([a-fA-F0-9]{32})/" + size + ext, u.path))
    return match[1] if match else None


def read_picture(url, remaining):
    """每一跳使用独立会话，不转发 Cookie、登录信息或重试限流响应。"""
    if url.startswith("//"):
        url = "https:" + url
    identity = picture_id(url)
    if not identity:
        raise PreviewError("不支持该题图地址。")
    limit = min(3 * _MIB, remaining)
    headers = {"Referer": "https://mooc1.chaoxing.com/", "Accept-Encoding": "identity",
               "Accept": "image/png,image/jpeg"}
    for hop in range(2):
        with requests.Session() as session:
            session.trust_env = False
            with session.get(url, headers=headers, allow_redirects=False, stream=True, timeout=15) as r:
                if not hop and r.status_code == 301:
                    target = urljoin(url, r.headers.get("Location", ""))
                    if (target == url or picture_id(target) != identity
                            or re.search("captcha|antispider", target, re.I)):
                        raise PreviewError("未跟随无法核实的题图跳转。")
                    url = target
                    continue
                mime = r.headers.get("Content-Type", "").split(";")[0].strip().lower()
                if r.status_code != 200:
                    raise PreviewError(f"题图请求返回 HTTP {r.status_code}，已停止。")
                if (mime not in {"image/png", "image/jpeg", "image/jpg", "application/octet-stream"}
                        or r.headers.get("Content-Encoding", "identity").lower() != "identity"):
                    raise PreviewError("题图响应异常或需要验证。")
                data = bytearray()
                for chunk in r.iter_content(65536):
                    if len(data) + len(chunk) > limit:
                        raise PreviewError("题图超过读取限额。")
                    data.extend(chunk)
                if (data.startswith(b"\x89PNG\r\n\x1a\n") and data[12:16] == b"IHDR"
                        and data.endswith(b"\0\0\0\0IEND\xaeB\x60\x82")):
                    return "png", bytes(data)
                if data.startswith(b"\xff\xd8\xff") and data.endswith(b"\xff\xd9"):
                    return "jpeg", bytes(data)
                raise PreviewError("题图格式异常或不完整。")


def preview(client, course, index, title="", include_images=False, clazzid="", *,
            attachment_ref="", save_dir=""):
    """仅允许读取作业列表中的详情入口，禁止进入作答和重做页面。"""
    from .attachments import describe, save_one
    if attachment_ref or save_dir:
        if not (title.strip() and save_dir and re.fullmatch("[a-f0-9]{24}", attachment_ref)):
            raise PreviewError("下载时请提供原样作业标题、附件引用和保存目录。")
        if include_images:
            raise PreviewError("请分开获取题图与附件。")
    course = (course or "").strip()
    clazzid = str(clazzid or "").strip()
    if (not course and not clazzid) or index < 1:
        raise PreviewError("请提供课程名（或 clazzid）和从 1 开始的作业序号。")
    matches = [c for c in client.fetch_courses()
               if (not course or course in c["name"])
               and (not clazzid or str(c["clazzid"]) == clazzid)]
    if course:
        matches = [c for c in matches if c["name"] == course] or matches
    if len(matches) != 1:
        raise PreviewError("无法唯一定位课程，请核对课名或指定 clazzid。")
    entries = client.fetch_homework(matches[0], refresh=True)["items"]
    if not 1 <= index <= len(entries):
        raise PreviewError("请先核对作业列表序号。")
    entry = entries[index - 1]
    clean_title = clean(entry["title"])
    if title and title not in (entry["title"], clean_title):
        raise PreviewError("作业标题与列表不符。")
    url = entry["url"]
    if not re.fullmatch(r"https://mooc1\.chaoxing\.com/(?:mooc-ans/)?mooc2/work/"
                        r"(?:task|preview|view)(?:\?[^\s#\\]*)?", url):
        raise PreviewError("没有可核实的预览入口，未进入作答页。")

    # 客户端通用适配器会重试 429。预览不重试，仅允许 1 次跳向 /work/view 或 /work/preview。
    headers = {"User-Agent": client.session.headers["User-Agent"]}
    view_re = re.compile(
        r"https://mooc1\.chaoxing\.com/(?:mooc-ans/)?mooc2/work/"
        r"(?:preview|view)(?:\?[^\s#\\]*)?")
    for hop in range(2):
        with requests.get(url, cookies=client.session.cookies, headers=headers,
                          timeout=client.timeout, allow_redirects=False) as r:
            if not hop and r.status_code in (301, 302, 303, 307, 308):
                loc = r.headers.get("Location", "") if hasattr(r, "headers") else ""
                if isinstance(loc, str) and loc:
                    target = urljoin(url, loc)
                    if (target != url and view_re.fullmatch(target)
                            and not re.search("captcha|antispider", target, re.I)):
                        url = target
                        continue
            if r.status_code != 200:
                raise PreviewError(f"预览返回 HTTP {r.status_code}，已停止，未跟随跳转。")
            entries_found = []
            items, sources = parse_questions(r.text, entries_found)
            break
    result = {"title": clean_title, "status": clean(entry["status"]), "index": index,
              "items": items, "imageCount": len(sources)}
    result["attachments"] = describe(entries_found, matches[0], clean_title)
    if attachment_ref:
        result["download"] = save_one(result["attachments"], entries_found, attachment_ref, save_dir)
    if not items:
        result["warning"] = "预览未提供完整题干，未进入作答页。"
    elif any(not q["stem"] for q in items):
        result["warning"] = "该作业题干为空（可能为仅标题或附件作答型作业），未进入作答页。"
    images = []
    if include_images:
        remaining = 6 * _MIB
        for src in sources:
            if len(images) >= 12 or not remaining:
                result["stopped"] = "已达本次题图数量或大小上限。"
                break
            try:
                fmt, data = read_picture(src, remaining)
            except PreviewError as exc:
                result["stopped"] = str(exc)
                break
            except (requests.RequestException, ValueError):
                result["stopped"] = "题图读取失败，已停止。"
                break
            images.append((fmt, data))
            remaining -= len(data)
    return result, images
