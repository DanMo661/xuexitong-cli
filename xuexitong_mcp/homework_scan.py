"""仅在用户查询截止看板时运行。按账号保存摘要，不落盘登录信息和带签名的链接。"""

import hashlib
import json
import re
import sqlite3
import time
from contextlib import closing
from copy import copy
from pathlib import Path
from urllib.parse import parse_qs, urljoin, urlsplit

import requests

from .questions import clean, needs_verification, visible_page

LIST_TTL = 120
DETAIL_TTL = 6 * 3600
UNKNOWN_TTL = 15 * 60
RESUME_TTL = 15 * 60
_DETAIL = re.compile(r"https://mooc1\.chaoxing\.com/(?:mooc-ans/)?mooc2/work/"
                     r"(task|preview|view)(?:\?[^\s#\\]*)?")


class ScanPaused(RuntimeError):
    """本轮禁止继续请求，已核实的部分结果仍可展示。"""

    def __init__(self, reason, rows=None):
        self.reason = reason
        self.rows = rows or []
        super().__init__(f"{reason}，作业查询已暂停，结果不完整。"
                         "请在学习通完成验证或确认限制解除后，使用原查询加 --resume 或 resume=true。不要自动重试。")


def _guard(response, **kwargs):
    """在 requests 跟随跳转之前识别验证，限制详情跳转到只读预览。"""
    status = response.status_code
    target = urljoin(response.url, response.headers.get("Location", ""))
    if status in (403, 429) or re.search("antispider|captcha", target, re.I):
        raise ScanPaused(f"访问受限或需要验证（HTTP {status}）")
    if response.is_redirect:
        from .client import URL_STUMIDDLE
        if response.request.url.split("?")[0] == URL_STUMIDDLE and target.split("?")[0] == (
                "https://mooc2-ans.chaoxing.com/mooc2-ans/mycourse/stu"):
            return
        src, dst = _DETAIL.fullmatch(response.url), _DETAIL.fullmatch(target)
        if src and src[1] == "task" and dst and dst[1] in ("view", "preview"):
            return
        raise ValueError("未跟随非预览跳转。")
    page = visible_page(response.text)
    if needs_verification(page) or (page.title and "访问验证" in page.title.get_text()):
        raise ScanPaused("页面要求人工验证或提示访问过于频繁")
    if status != 200 or any(marker in response.text for marker in (
            "用户登录", "passport2.chaoxing.com/login", "没有此页面访问权限")):
        raise ValueError("无法核实作业页面。")


def _digest(*parts):
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()


def _fresh(stamp, ttl):
    return 0 <= time.time() - stamp < ttl


def _known(row):
    """复用列表时也要检查详情本身的时间戳，不能因重读列表而延长有效期。"""
    return "checked" in row and _fresh(row["checked"], DETAIL_TTL if row["deadline"] else UNKNOWN_TTL)


def _item_key(item):
    """忽略临时签名变化；无作业编号时宁可少复用。"""
    url = item["url"]
    try:
        query = parse_qs(urlsplit(url).query)
    except ValueError:
        query = {}
    work = query.get("workId") or query.get("workid") or []
    identity = work[0] if len(work) == 1 and work[0].isdigit() else url
    return _digest(identity, item["title"], item["status"])


def _course(reader, course, prior, refresh, record):
    """先核实当前未交列表，逐项复用未过期的截止时间。"""
    from .client import is_homework_pending, parse_homework_detail
    # 每轮独立 reader 使用空内存缓存，不复用客户端上一轮的签名。
    hw = reader.fetch_homework(course)
    old = {r["key"]: r for r in prior.get("items", []) if r.get("checked")}
    for it in hw["items"]:
        if not is_homework_pending(it["status"]):
            continue
        key = _item_key(it)
        url = it["url"] if _DETAIL.fullmatch(it["url"]) else ""
        row = {"key": key, "title": clean(it["title"]), "status": clean(it["status"]) or "未知",
               "deadline": None, "url": url}
        record["items"].append(row)
        prev = old.get(key)
        if not refresh and prev and _known(prev):
            row.update(checked=prev["checked"], deadline=prev["deadline"])
        elif url:
            try:
                row["deadline"] = parse_homework_detail(reader.get(url).text)["deadline"]
                row["checked"] = time.time()
            except (requests.RequestException, ValueError):
                pass  # 普通详情请求失败时不复用为已核实的结果
    record["at"] = time.time()


def _rows(course, record):
    """缓存行没有签名链接，只有本轮从列表原样读取的行可能包含链接。"""
    return [{"course": course["name"], "title": it["title"], "status": it["status"],
             "url": it.get("url", ""), "deadline": it["deadline"]} for it in record["items"]]


def _run(db, reader, resolve, errors, refresh, resume):
    """按账号串行扫描。仅对本次中断前已完成的课程延长续查复用窗口。"""
    db.execute("BEGIN IMMEDIATE")
    db.execute("CREATE TABLE IF NOT EXISTS cache (id TEXT PRIMARY KEY, data TEXT NOT NULL, saved REAL)")
    db.execute("DELETE FROM cache WHERE id != 'pause' AND saved < ?", (time.time() - DETAIL_TTL,))

    def read(key):
        row = db.execute("SELECT data FROM cache WHERE id=?", (key,)).fetchone()
        return json.loads(row[0]) if row else {}

    def save(key, record):
        if "items" in record:
            fields = ("key", "title", "status", "deadline", "checked")
            items = [{k: it[k] for k in fields if k in it} for it in record["items"]]
            record = {**record, "items": items}
        db.execute("INSERT OR REPLACE INTO cache VALUES (?,?,?)", (key, json.dumps(record), time.time()))

    pause = read("pause")
    if pause and not resume:
        raise ScanPaused(pause["reason"])
    if resume and not pause:
        raise ValueError("当前账号没有暂停的作业查询。")
    rows, done = [], []
    try:
        courses = resolve(reader)
        if not courses:
            raise ValueError("无法确认课程范围，未扫描作业。")
        for course in courses:
            key = _digest(course["courseid"], course["clazzid"])
            prior = read(key)
            ttl = RESUME_TTL if key in pause.get("done", []) else LIST_TTL
            if (not refresh and "at" in prior and _fresh(prior["at"], ttl)
                    and all(_known(it) for it in prior["items"] if "checked" in it)):
                rows.extend(_rows(course, prior))
                done.append(key)
                continue
            record = {"items": []}
            try:
                _course(reader, course, prior, refresh, record)
            except ScanPaused:
                save(key, record)
                rows.extend(_rows(course, record))
                raise
            except (requests.RequestException, RuntimeError, ValueError):
                db.execute("DELETE FROM cache WHERE id=?", (key,))
                if errors is not None:
                    errors.append(course["name"])
                continue
            rows.extend(_rows(course, record))
            save(key, record)
            done.append(key)
    except ScanPaused as exc:
        save("pause", {"reason": exc.reason, "done": done})
        db.commit()
        raise ScanPaused(exc.reason, rows) from None
    db.execute("DELETE FROM cache WHERE id='pause'")
    db.commit()
    return rows


def scan(client, resolve, errors, refresh=False, resume=False):
    """独立会话使用 requests 默认的零重试策略，不更改其他工具的网络行为。"""
    from .client import URL_BASE
    if refresh and resume:
        raise ValueError("强制刷新和断点续查不能同时使用。")
    reader = copy(client)
    with requests.Session() as session:
        session.headers.update(client.session.headers)
        session.cookies.update(client.session.cookies)
        session.hooks["response"].append(_guard)
        reader.session = session
        reader._hw_cache = {}
        if refresh or resume:
            reader._courses_cache = None
        reader._base_html = client._base_html or reader.get(URL_BASE).text
        uid = re.search(r"\b(?:var|let|const)\s+uid\s*=\s*['\"]?(\d+)\b", reader._base_html)
        if not uid or not int(uid[1]):
            raise ValueError("无法核实当前账号，未读取作业缓存或开始扫描。")
        root = Path(client.config_dir) / "homework_cache"
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            with closing(sqlite3.connect(root / (_digest(uid[1]) + ".sqlite3"), timeout=0)) as db:
                return _run(db, reader, resolve, errors, refresh, resume)
        except sqlite3.Error:
            raise RuntimeError("作业缓存正被占用或无法读写，已停止查询。") from None
