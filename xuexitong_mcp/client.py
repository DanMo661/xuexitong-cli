# -*- coding: utf-8 -*-
"""学习通（超星）HTTP 客户端：会话管理、登录、全部数据接口。

本模块只负责"取数据并解析成结构化对象"，不负责文案渲染——
MCP 工具层的可读文本输出见 server.py。

所有请求自动携带本地持久化 cookie；遇到登录态失效会自动重登录并重试一次。
凭据解析优先级：显式参数 > 环境变量 CHAOXING_PHONE/CHAOXING_PASSWORD > config.json。
"""

from __future__ import annotations

import base64
import contextlib
import html as html_mod
import ipaddress
import json
import os
import re
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from urllib.parse import unquote, urljoin, urlsplit
from datetime import date, datetime, time as dtime, timedelta, timezone
from Crypto.Cipher import AES
from Crypto.Util.Padding import pad, unpad

from .term import ManualTerm, filter_courses

# ---------------------------------------------------------------- 常量

TIMEOUT = 20.0            # 常规接口超时（秒）
DOWNLOAD_TIMEOUT = (10.0, 120.0)  # 下载：(连接, 读取) 分别限时
LOGIN_STATE_TTL = 300.0   # 登录探测结果缓存 5 分钟，减少每工具一次的探测请求
COURSES_CACHE_TTL = 300.0  # 课程列表缓存 5 分钟（同一对话内反复查课名免重复拉全页）
HOMEWORK_CACHE_TTL = 120.0  # 单课作业列表缓存 2 分钟（截止看板会连查多课，重复调用免重拉）
SCHEDULE_FULL_TTL = 600.0   # 全学期课表（逐周合并）缓存 10 分钟（一次要拉 ~20 周数据）
_TZ_CN = timezone(timedelta(hours=8))  # 学习通时间戳均为北京时间

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/118.0.0.0 Safari/537.36")
AES_KEY = AES_IV = b"u2oh6Vu^HWe4_AES"

URL_LOGIN = "https://passport2.chaoxing.com/fanyalogin"
URL_ACCOUNT_MANAGE = "https://passport2.chaoxing.com/mooc/accountManage"
URL_BASE = "https://i.chaoxing.com/base"
URL_SCHEDULE = "https://kb.chaoxing.com/pc/curriculum/getMyLessons"
URL_COURSELIST = "https://mooc2-ans.chaoxing.com/mooc2-ans/visit/courselistdata"
URL_STUMIDDLE = "https://mooc1.chaoxing.com/visit/stucoursemiddle"
URL_COURSE_NOTICES = "https://mooc2-ans.chaoxing.com/mooc2-ans/mycourse/coursenotices"
URL_WRONG_PAGE = "https://mooc2-ans.chaoxing.com/mooc2-ans/wrongque/page"
URL_WRONG_DATA = "https://mooc2-ans.chaoxing.com/mooc2-ans/wrongque/data"
URL_DATALIST = "https://mooc2-ans.chaoxing.com/mooc2-ans/coursedata/stu-datalist"
URL_DOWNLOAD = "https://mooc1.chaoxing.com/coursedata/downloadData"
URL_WORKLIST = "https://mooc1.chaoxing.com/mooc2/work/list"
URL_EXAMLIST = "https://mooc1-api.chaoxing.com/exam-ans/exam/test/examcode/examlist"
URL_CHAPTER = "https://mooc2-ans.chaoxing.com/mooc2-ans/mycourse/studentcourse"
URL_NOTICELIST = "https://notice.chaoxing.com/pc/notice/getNoticeList"
URL_PAN_INDEX = "https://pan-yz.cldisk.com/pcuserpan/index"
URL_PAN_LIST = "https://pan-yz.cldisk.com/opt/listres"
URL_PAN_DOWNLOAD = "https://pan-yz.cldisk.com/download/downloadFileV2"
URL_ACTIVELIST = "https://mobilelearn.chaoxing.com/v2/apis/active/student/activelist"
URL_ANTISPIDER = "https://mooc1.chaoxing.com/antispiderShowVerify.ac"

LOGIN_MARKERS = ("passport2.chaoxing.com/login", "用户登录")


# ---------------------------------------------------------------- 纯函数（可独立单测）

def aes_encrypt(text: str) -> str:
    """学习通登录参数的 AES-128-CBC/PKCS7 加密 + base64（key=iv 固定值）。"""
    cipher = AES.new(AES_KEY, AES.MODE_CBC, AES_IV)
    return base64.b64encode(cipher.encrypt(pad(text.encode("utf-8"), 16))).decode()


def aes_decrypt(b64_text: str) -> str:
    """逆运算（单测校验用，业务流程用不到）。"""
    cipher = AES.new(AES_KEY, AES.MODE_CBC, AES_IV)
    raw = base64.b64decode(b64_text)
    return unpad(cipher.decrypt(raw), 16).decode("utf-8")


def strip_tags(text: str) -> str:
    """去掉 script/style/HTML 标签并压缩空白，得到可读纯文本。"""
    text = re.sub(r"<script[\s\S]*?</script>|<style[\s\S]*?</style>", " ", text)
    text = re.sub(r"<[^>]+>", " ", text)
    return html_mod.unescape(" ".join(text.split()))


def hidden_value(page_html: str, input_id: str) -> str:
    """提取页面里 <input type="hidden" id="X" value="Y"> 的 value。"""
    esc = re.escape(str(input_id))
    m = re.search(r'id="%s"[^>]*value="([^"]*)"' % esc, page_html) or \
        re.search(r'value="([^"]*)"[^>]*id="%s"' % esc, page_html)
    return m.group(1) if m else ""


def parse_courses(html: str) -> list[dict]:
    """从 courselistdata 页面 HTML 解析课程列表。

    返回 [{name, teacher, courseid, clazzid, cpi}]，按出现顺序去重。
    """
    courses, seen = [], set()
    for m in re.finditer(r"stucoursemiddle\?courseid=(\d+)&clazzid=(\d+)&cpi=(\d+)", html):
        cid, clazz, cpi = m.groups()
        if (cid, clazz, cpi) in seen:
            continue
        seen.add((cid, clazz, cpi))
        seg = html[m.end():m.end() + 2500]
        nm = re.search(r'course-name[^>]*title="([^"]+)"', seg)
        # 老师在 <p class="line2 color3" title="姓名">（color2 是学校名，别取错）；
        # 旧版页面用 <p class="overHidden2">，留作兜底
        teacher = ""
        tp = re.search(r'<p class="line2 color3"[^>]*title="([^"]+)"', seg)
        if tp:
            teacher = tp.group(1).strip()
        else:
            for pm in re.finditer(r'<p class="overHidden2"[^>]*>([^<]{2,15})</p>', seg):
                txt = pm.group(1).strip()
                if txt and txt != (nm.group(1) if nm else ""):
                    teacher = txt
                    break
        courses.append({
            "name": html_mod.unescape(nm.group(1)) if nm else "?",
            "teacher": html_mod.unescape(teacher),
            "courseid": cid, "clazzid": clazz, "cpi": cpi,
        })
    return courses


def parse_materials(html: str) -> list[dict]:
    """解析资料区 datalist 页面，返回 [{type, name, data_id, enc}]。

    type 为 "afolder"（文件夹，enc 用于下钻）或文件类型名（如 doc/pdf/ppt）。
    """
    items = []
    for m in re.finditer(
            r"<dt onclick=\"toOpen\('([^']*)','([^']*)',(\d+),'([^']*)',\s*"
            r"'([^']*)','([^']*)',([^,]+),([^,]+),'([^']*)','([^']*)'", html):
        raw_name, dtype, dataid, fenc = m.group(1), m.group(2), m.group(3), m.group(10)
        items.append({"type": dtype, "name": unquote(raw_name),
                      "data_id": int(dataid), "enc": fenc})
    return items


def parse_cd_filename(content_disposition: str) -> str:
    """从 Content-Disposition 还原文件名。

    学习通 CDN 的 filename* 常是"裸 UTF-8 字节"而非标准百分号编码，
    requests 按 latin-1 解码后需还原 bytes 再按 utf-8 解一次。
    """
    m = re.search(r"filename\*=(?:UTF-8|utf-8)''([^;]+)", content_disposition)
    if not m:
        m = re.search(r'filename="?([^";]+)"?', content_disposition)
    if not m:
        return ""
    raw = m.group(1).strip()
    try:
        return raw.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return unquote(raw)


def is_antispider_location(location: str) -> bool:
    """302 Location 是否指向反爬验证页（downloadData 被 9010 拦截的标志）。"""
    return "antispider" in str(location or "")


def _is_antispider_text(body: str) -> bool:
    """响应体是否为 9010 反爬提示页（CDN 202 时靠它区分限流与拦截）。"""
    t = strip_tags(str(body or ""))
    return "9010" in t and "验证码" in t


_CHAOXING_COOKIE_DOMAINS = ("chaoxing.com", "cldisk.com")
_MAX_PAN_DOWNLOAD_BYTES = 500 * 1024 * 1024


def _is_host_in_domains(host: str, domains: tuple[str, ...]) -> bool:
    """判断主机名是否精确匹配或属于给定域名后缀。"""
    norm = str(host or "").rstrip(".").lower()
    if not norm:
        return False
    return any(norm == d or norm.endswith("." + d) for d in domains)


def validate_https_url(url: str, *, allowed_domains: tuple[str, ...] | None = None,
                       block_private_ips: bool = True) -> str:
    """校验外部 URL：仅允许无凭据、无控制字符的 HTTPS 地址，并拦截内网/回环 IP 字面量。"""
    raw = str(url or "")
    if not raw or len(raw) > 8192 or re.search(r"[\s\\\x00-\x1f\x7f]", raw):
        raise RuntimeError("拒绝访问不安全的 URL（格式异常）")
    try:
        u = urlsplit(raw)
    except ValueError as e:
        raise RuntimeError(f"拒绝访问不安全的 URL：{e}") from None
    if u.scheme.lower() != "https" or not u.hostname:
        raise RuntimeError("拒绝访问不安全的 URL（仅允许 HTTPS 协议）")
    if u.username is not None or u.password is not None:
        raise RuntimeError("拒绝访问不安全的 URL（禁止携带用户信息）")
    host = u.hostname.rstrip(".").lower()
    if allowed_domains is not None and not _is_host_in_domains(host, allowed_domains):
        raise RuntimeError("拒绝访问非预期域名的 URL")
    if block_private_ips:
        if host == "localhost" or host.endswith(".localhost") or host.endswith(".local"):
            raise RuntimeError("拒绝访问本地地址")
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            ip = None
        if ip is not None and not ip.is_global:
            raise RuntimeError("拒绝访问非公网 IP 地址")
    return raw


_WIN_RESERVED_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
)


def atomic_write_json(path, data, *, indent: int | None = None,
                      ensure_ascii: bool = False, private: bool = False) -> None:
    """安全原子写 JSON：自动建父目录 + 同目录临时文件 + os.replace。
    private=True 时在支持的系统上收紧文件权限为 0o600。"""
    target = os.fspath(path)
    parent = os.path.dirname(os.path.abspath(target))
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=parent,
            prefix=".tmp_", suffix=".json", delete=False
        ) as f:
            tmp_path = f.name
            json.dump(data, f, ensure_ascii=ensure_ascii, indent=indent)
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                pass
        if private:
            try:
                os.chmod(tmp_path, 0o600)
            except OSError:
                pass
        os.replace(tmp_path, target)
        tmp_path = None
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def resolve_data_dir() -> Path:
    """统一解析用户数据目录：XXT_HOME > PyInstaller exe 目录 > 含 config.json 的候选目录 > 仓库根。

    非 editable 安装在 site-packages/dist-packages 时绝不往包目录写数据，
    无配置时回落到 ~/.xuexitong-cli。
    """
    xxt_home = os.environ.get("XXT_HOME")
    if xxt_home:
        return Path(os.path.expanduser(xxt_home))
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    pkg_dir = Path(__file__).resolve().parent
    root_dir = pkg_dir.parent
    in_site = any(p in ("site-packages", "dist-packages")
                  for p in root_dir.parts)
    cwd = Path(os.getcwd())
    candidates = [cwd] if in_site else [root_dir, pkg_dir, cwd]
    for d in candidates:
        if (d / "config.json").exists():
            return d
    if in_site:
        return Path.home() / ".xuexitong-cli"
    return root_dir


def sanitize_filename(name: str, fallback: str = "download.bin") -> str:
    """把服务器给的文件名清理成安全的本地文件名（防路径穿越、双向覆盖符、非法字符与保留设备名）。"""
    raw = re.sub(r"[\x7f-\x9f\u202a-\u202e\u2066-\u2069]", "", str(name or ""))
    raw = raw.strip(" .").replace("..", "_")
    raw = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", raw)
    raw = " ".join(raw.split()).strip(" .")
    if not raw:
        raw = fallback
    stem, ext = os.path.splitext(raw)
    if len(ext) > 32:
        stem, ext = raw, ""
    ext = ext.rstrip(" .")
    stem = stem.rstrip(" .")
    if not stem:
        stem, ext = os.path.splitext(fallback)
    base_token = stem.split(".", 1)[0].strip().upper()
    if base_token in _WIN_RESERVED_NAMES:
        stem = "_" + stem
    max_stem = max(1, 120 - len(ext))
    if len(stem) > max_stem:
        stem = stem[:max_stem].rstrip(" .") or "_"
    result = (stem + ext).strip(" .")
    return result or fallback


def _read_preview_text(resp, max_bytes: int = 4096) -> str:
    """流式响应下只按块读前 max_bytes 字节做反爬判定，避免 r.text 全量读入内存。"""
    buf = bytearray()
    try:
        for chunk in resp.iter_content(chunk_size=1024):
            if not chunk:
                continue
            need = max_bytes - len(buf)
            if need <= 0:
                break
            buf.extend(chunk[:need])
            if len(buf) >= max_bytes:
                break
    except Exception:
        pass
    enc = getattr(resp, "encoding", None) or "utf-8"
    return bytes(buf).decode(enc, errors="replace")


def _open_download(save_dir: str, filename: str) -> BinaryIO:
    """独占创建下载文件，重名时在扩展名前加编号，避免并发下载互相覆盖。"""
    name = sanitize_filename(filename)
    stem, ext = os.path.splitext(name)
    for index in range(1000):
        candidate = name if index == 0 else f"{stem} ({index}){ext}"
        try:
            return open(os.path.join(save_dir, candidate), "xb")
        except FileExistsError:
            continue
    raise FileExistsError("同名文件过多，请更换文件名或下载目录")


def week_in_schedule(weeks_str: str, week: int) -> bool:
    """课表 lessons 的 weeks 字段（"1,2,3" / "1-16" / "1-5,8,10-12"）是否包含 week。"""
    for part in str(weeks_str or "").split(","):
        part = part.strip()
        if "-" in part:
            a, _, b = part.partition("-")
            if a.strip().isdigit() and b.strip().isdigit() and int(a) <= week <= int(b):
                return True
        elif part.isdigit() and int(part) == week:
            return True
    return False


def parse_homework_detail(html: str) -> dict:
    """从作业详情页（mooc-ans/mooc2/work/task）提取结构化信息。

    页面为服务端渲染 + 前端填充混合，strip 后文本形如：
    "作业详情 实验4 整体调试实验报告 题量: 1 满分: 100
     作答时间: 06-21 18:51 至 07-01 18:51 智能分析 68 分 ..."
    解析不到的字段保持 None（不同题型页面结构有差异，尽力而为不报错）。
    """
    text = strip_tags(html)
    out = {"title": None, "question_count": None, "full_score": None,
           "start_time": None, "deadline": None, "score": None}
    # 标题夹在最后一个"作业详情"标记与"题量"之间（页面 <title> 也含"作业详情"，
    # 所以不能直接取第一个标记）
    m = re.search(r"题量[:：]", text)
    if m:
        head = text[:m.start()]
        k = head.rfind("作业详情")
        if k >= 0:
            title = head[k + 4:].strip()
            if title:
                out["title"] = title
    m = re.search(r"题量[:：]\s*(\d+)", text)
    if m:
        out["question_count"] = int(m.group(1))
    m = re.search(r"满分[:：]\s*(\d+)", text)
    if m:
        out["full_score"] = int(m.group(1))
    m = re.search(
        r"作答时间[:：]\s*((?:\d{4}-)?\d{1,2}-\d{1,2}\s+\d{1,2}:\d{2})\s*至\s*"
        r"((?:\d{4}-)?\d{1,2}-\d{1,2}\s+\d{1,2}:\d{2})", text)
    if m:
        out["start_time"], out["deadline"] = m.group(1), m.group(2)
    m = (re.search(r"智能分析\s*(\d+(?:\.\d+)?)\s*分", text)
         or re.search(r"(?:得分|总评|成绩|批阅)[:：]?\s*(\d+(?:\.\d+)?)\s*分", text))
    if m:
        out["score"] = m.group(1)
    return out


def expand_weeks(weeks_str: str) -> list[int]:
    """课表 weeks 字段展开为周数列表（"1,2,3" / "1-16" / "1-5,8,10-12"）。"""
    weeks: list[int] = []
    for part in str(weeks_str or "").split(","):
        part = part.strip()
        if "-" in part:
            a, _, b = part.partition("-")
            if a.strip().isdigit() and b.strip().isdigit():
                weeks.extend(range(int(a), int(b) + 1))
        elif part.isdigit():
            weeks.append(int(part))
    return sorted(set(weeks))


def compress_weeks(weeks) -> str:
    """expand_weeks 的逆运算：[1,2,3,5,8,9] → "1-3,5,8-9"。
    全学期逐周合并课表时，把重复出现的同一节课压回周次串。"""
    out: list[str] = []
    start = prev = None
    for w in sorted({int(x) for x in weeks}):
        if prev is not None and w == prev + 1:
            out[-1] = f"{start}-{w}"
        else:
            start = w
            out.append(str(w))
        prev = w
    return ",".join(out)


def ms_to_date(ms) -> date:
    """毫秒时间戳 → 北京时间日期（课表 firstWeekDate 等服务端时间戳均为北京时区）。"""
    return datetime.fromtimestamp(int(ms) / 1000, tz=_TZ_CN).date()


def parse_section_times(config_array) -> list[tuple[dtime, dtime]]:
    """curriculum.lessonTimeConfigArray（["8:00-8:50", ...]）→ 按节次排列的
    [(上课时间, 下课时间)]，是学校真实节次表，供日历导出与日期显示使用。"""
    out: list[tuple[dtime, dtime]] = []
    for item in config_array or []:
        m = re.match(r"(\d{1,2}):(\d{2})-(\d{1,2}):(\d{2})", str(item).strip())
        if m:
            h1, m1, h2, m2 = map(int, m.groups())
            out.append((dtime(h1, m1), dtime(h2, m2)))
    return out


def parse_exam_rows(raw_rows, now=None) -> list[dict]:
    """fetch_exams 的 tds 行 → 结构化行（含 start/end datetime）。

    列序以 server.py 排版为准：tds[1]名称 tds[2]时间 tds[3]时长
    tds[4]考试状态 tds[5]作答状态 tds[6]分数 tds[7]方式。
    解析失败整行跳过——页面格式漂移时不至于拖垮整块看板。
    """
    now = now or datetime.now(_TZ_CN)
    out = []
    for tds in raw_rows:
        if not isinstance(tds, list) or len(tds) < 8:
            continue
        name, time_s = (tds[1] or "").strip(), (tds[2] or "").strip()
        m = re.match(r"(\d{4}-\d{2}-\d{2})\s+(\d{1,2}:\d{2})", time_s)
        e = re.search(r"至\s*(\d{4}-\d{2}-\d{2})\s+(\d{1,2}:\d{2})", time_s)
        if not name or not m:
            continue
        try:
            start = datetime.strptime(f"{m.group(1)} {m.group(2)}",
                                      "%Y-%m-%d %H:%M")
            end = datetime.strptime(f"{e.group(1)} {e.group(2)}",
                                    "%Y-%m-%d %H:%M") if e else start
        except ValueError:
            continue
        out.append({"name": name, "start": start, "end": end,
                    "durationMin": (tds[3] or "").strip(),
                    "status": (tds[4] or "").strip(),
                    "answer": (tds[5] or "").strip(),
                    "score": (tds[6] or "").strip(),
                    "mode": (tds[7] or "").strip()})
    return out


def nearest_datetime_for(month_day: str, today: date) -> datetime | None:
    """解析作业作答时间："YYYY-MM-DD HH:MM" 或无年份的 "MM-DD HH:MM"。

    无年份时取与今天最接近的年份（去年/今年/明年三选一）补全，跨年作业
    （12 月留的作业 1 月截止）才能排对顺序。解析失败返回 None。
    """
    s = str(month_day or "").strip()
    m_full = re.match(r"(\d{4})-(\d{1,2})-(\d{1,2})\s+(\d{1,2}):(\d{2})", s)
    if m_full:
        try:
            yr, mo, d, hh, mm = map(int, m_full.groups())
            return datetime(yr, mo, d, hh, mm)
        except ValueError:
            return None
    m = re.match(r"(\d{1,2})-(\d{1,2})\s+(\d{1,2}):(\d{2})", s)
    if not m:
        return None
    mo, d, hh, mm = map(int, m.groups())
    best: datetime | None = None
    for year in (today.year - 1, today.year, today.year + 1):
        try:
            cand = datetime(year, mo, d, hh, mm)
        except ValueError:  # 2月30日之类的不存在日期
            continue
        if best is None or abs((cand.date() - today).days) < abs((best.date() - today).days):
            best = cand
    return best


_ACTIVITY_TYPES = {
    2: "签到",
    4: "抢答",
    5: "主题讨论",
    11: "选人",
    14: "问卷",
    23: "评分",
    35: "分组任务",
    42: "随堂测验",
    43: "投票",
    45: "通知",
}
_SIGN_SUBTYPES = {
    "0": "普通签到",
    "2": "二维码签到",
    "3": "手势签到",
    "4": "位置签到",
    "5": "签到码签到",
}
_ACTIVITY_STATUS = {0: "未开始", 1: "进行中", 2: "已结束"}


def _ms_to_str(ms) -> str:
    """毫秒时间戳（int 或数字串）→ 北京时间 "YYYY-MM-DD HH:MM"，无效返回空串。"""
    if ms is None or ms == "":
        return ""
    s = str(ms).strip()
    if s.isdigit() and len(s) >= 13:
        try:
            return datetime.fromtimestamp(int(s) / 1000, tz=_TZ_CN).strftime("%Y-%m-%d %H:%M")
        except (OverflowError, OSError, ValueError):
            return ""
    return ""


def notice_time_str(it: dict) -> str:
    """统一提取通知时间（优先 sendTime，其次 completeTime）→ "YYYY-MM-DD HH:MM"。"""
    for key in ("sendTime", "completeTime"):
        v = it.get(key)
        if v in (None, ""):
            continue
        ms_s = _ms_to_str(v)
        if ms_s:
            return ms_s
        s = str(v).strip()
        if s:
            return s[:16]
    return ""


def parse_notice_attachments(raw) -> list[dict]:
    """解析通知 attachment 字段（JSON 串或 list/dict）为结构化附件列表。"""
    if not raw:
        return []
    obj = raw
    if isinstance(raw, str):
        try:
            obj = json.loads(raw)
        except (ValueError, TypeError):
            return []
    items = obj if isinstance(obj, list) else ([obj] if isinstance(obj, dict) else [])
    out: list[dict] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        att_type = item.get("attachmentType")
        web = item.get("att_web") if isinstance(item.get("att_web"), dict) else {}
        cloud = item.get("att_clouddisk") if isinstance(item.get("att_clouddisk"), dict) else {}
        kind = str(web.get("examOrWork") or "").strip().lower()
        if not kind:
            if cloud:
                kind = "file"
            elif att_type == 25:
                kind = "task"
            else:
                kind = f"type_{att_type}" if att_type is not None else "other"
        title = strip_tags(web.get("title") or cloud.get("name") or item.get("title") or "")
        entry: dict = {"kind": kind, "title": title}
        if web.get("courseId"):
            entry["course_id"] = str(web["courseId"])
        if web.get("clazzId"):
            entry["clazz_id"] = str(web["clazzId"])
        if web.get("examOrWorkId") or item.get("examOrTextId"):
            entry["target_id"] = str(web.get("examOrWorkId") or item.get("examOrTextId"))
        out.append(entry)
    return out


def _safe_int(value, default: int = 0) -> int:
    """安全转整型，兼容 None / 空串 / '--' 等非数字值。"""
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def parse_student_id(html: str) -> str:
    """从 passport2 accountManage 页面提取学号/工号（优先未脱敏项）。"""
    if not html:
        return ""
    candidates: list[str] = []
    for raw in re.findall(r'<p[^>]*class="[^"]*\bxuehao\b[^"]*"[^>]*>([\s\S]*?)</p>', html):
        txt = strip_tags(raw)
        m = re.search(r"学号(?:/工号)?[:：]\s*([A-Za-z0-9*_-]+)", txt)
        if m:
            candidates.append(m.group(1).strip())
    for val in candidates:
        if "*" not in val:
            return val
    return candidates[0] if candidates else ""


def parse_course_notices(html: str) -> list[dict]:
    """解析 coursenotices 弹窗 HTML 为 [{label, content}] 列表。"""
    if not html:
        return []
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "html.parser")
    out: list[dict] = []
    for li in soup.select("ul.course-details > li, .course-details li"):
        lbl_el = li.select_one(".label")
        box_el = li.select_one(".right-box")
        label = strip_tags(str(lbl_el)).rstrip("：:") if lbl_el else ""
        content = strip_tags(str(box_el)) if box_el else strip_tags(str(li))
        if content:
            out.append({"label": label or "课程公告", "content": content})
    return out


def parse_wrong_questions(html: str) -> list[dict]:
    """解析 mooc2-ans/wrongque/data 返回的错题 HTML 片段为结构化列表。"""
    if not html:
        return []
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "html.parser")
    if soup.select_one(".empty-date") and not soup.select(".questionLi, .question-item, .wrong-item"):
        return []
    for bad in soup.select("script, style, template, noscript"):
        bad.decompose()
    blocks = soup.select(".questionLi, .question-item, .wrong-item, .mark_item")
    out: list[dict] = []
    for idx, blk in enumerate(blocks, 1):
        type_el = blk.select_one(".colorShallow, .questionType, .type")
        qtype = strip_tags(str(type_el)).strip("()（） ") if type_el else ""
        stem_el = blk.select_one(".qtContent, .mark_name, .question-title, .Zy_TItle, .stem")
        stem = strip_tags(str(stem_el)) if stem_el else strip_tags(str(blk))
        if qtype and stem.startswith(qtype):
            stem = stem[len(qtype):].strip()
        options = [strip_tags(str(opt)) for opt in blk.select(".num_option, .option-content, .optionContent") if strip_tags(str(opt))]
        ans_el = blk.select_one(".mark_answer, .answer, .correctAnswer")
        answer = strip_tags(str(ans_el))[:200] if ans_el else ""
        if stem:
            out.append({"index": idx, "type": qtype, "stem": stem,
                        "options": options, "answer": answer})
    return out


def parse_activities(payload: dict) -> list[dict]:
    """解析 mobilelearn activelist JSON 为结构化课堂活动列表（签到/测验/投票等）。"""
    if not isinstance(payload, dict):
        return []
    data = payload.get("data") or {}
    raw_list = data.get("activeList") if isinstance(data, dict) else []
    out: list[dict] = []
    for it in raw_list or []:
        if not isinstance(it, dict):
            continue
        t_raw = it.get("activeType")
        if t_raw is None:
            t_raw = it.get("type")
        t_id = _safe_int(t_raw, -1)
        base_name = _ACTIVITY_TYPES.get(t_id, f"活动({t_id})")
        if t_id == 2:
            sub = _SIGN_SUBTYPES.get(str(it.get("otherId", "")).strip())
            if sub:
                base_name = sub
        st_code = _safe_int(it.get("status", -1), -1)
        st_label = _ACTIVITY_STATUS.get(st_code, "未知")
        start_s = _ms_to_str(it.get("startTime"))
        end_s = _ms_to_str(it.get("endTime"))
        out.append({
            "id": str(it.get("id") or ""),
            "type_id": t_id,
            "type_name": base_name,
            "title": strip_tags(it.get("nameOne") or "") or base_name,
            "status_code": st_code,
            "status": st_label,
            "participated": str(it.get("userStatus", "")) == "1",
            "time": start_s or str(it.get("nameFour") or "").strip(),
            "start_time": start_s,
            "end_time": end_s,
            "attend_num": _safe_int(it.get("attendNum"), 0),
            "release_num": _safe_int(it.get("releaseNum"), 0),
        })
    return out


_DONE_MARKS = ("已完成", "已提交", "待批阅", "已批阅", "已批改")


def is_homework_pending(status: str) -> bool:
    """作业是否"还没交/需要关注"：已完成与已提交（待批阅/已批阅）不算；
    待提交、未提交、进行中、已截止（未交）、空状态都算。"""
    s = (status or "").strip()
    return not any(mark in s for mark in _DONE_MARKS)


def escape_ics(text: str) -> str:
    """RFC 5545 文本转义（反斜杠/分号/逗号/换行，防 CRLF 行注入）。"""
    s = str(text).replace("\r\n", "\n").replace("\r", "\n")
    return (s.replace("\\", "\\\\").replace(";", "\\;")
            .replace(",", "\\,").replace("\n", "\\n"))


def build_ics(lessons: list[dict], curriculum: dict, cal_name: str = "课表") -> str:
    """学期课表 → RFC 5545 iCalendar 文本（CRLF 行尾，浮动本地时间）。

    日期来自 curriculum.firstWeekDate（第 1 周周一，毫秒时间戳），上课/
    下课钟点来自 curriculum.lessonTimeConfigArray（学校真实节次表）——
    全是服务端下发的数据，不本地猜时间。每节课自带 30 分钟前提醒。
    """
    first = curriculum.get("firstWeekDate") or curriculum.get("firstWeekDateReal")
    if not first:
        raise RuntimeError("课表缺少 firstWeekDate，无法确定学期起始日期")
    first_monday = ms_to_date(first)
    section_times = parse_section_times(curriculum.get("lessonTimeConfigArray"))
    if not section_times:
        raise RuntimeError("课表缺少 lessonTimeConfigArray（节次时间表），无法确定上下课时间")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0",
             "PRODID:-//xuexitong-cli//schedule//CN",
             f"X-WR-CALNAME:{escape_ics(cal_name)}"]
    for les in lessons:
        begin = int(les.get("beginNumber") or 1)
        length = int(les.get("length") or 1)
        if begin < 1 or begin > len(section_times):
            continue
        start_t = section_times[begin - 1][0]
        end_t = section_times[min(begin + length - 2, len(section_times) - 1)][1]
        name = les.get("name") or les.get("displayCourseName") or "课程"
        where = les.get("location") or les.get("onlineLocation") or "待定"
        dow = int(les.get("dayOfWeek") or 1)
        for w in expand_weeks(les.get("weeks")):
            day = first_monday + timedelta(days=(w - 1) * 7 + dow - 1)
            uid = f"{les.get('lessonId') or 'l'}-{begin}-{w}@xuexitong-cli"
            lines += ["BEGIN:VEVENT",
                      f"UID:{uid}",
                      f"SUMMARY:{escape_ics(name)}",
                      f"DTSTART:{day:%Y%m%d}T{start_t:%H%M}00",
                      f"DTEND:{day:%Y%m%d}T{end_t:%H%M}00",
                      f"LOCATION:{escape_ics(where)}",
                      f"DESCRIPTION:{escape_ics(les.get('teacherName') or '')} "
                      f"第{begin}-{begin + length - 1}节 第{w}周",
                      "BEGIN:VALARM", "TRIGGER:-PT30M", "ACTION:DISPLAY",
                      "DESCRIPTION:30分钟后上课", "END:VALARM",
                      "END:VEVENT"]
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines)


# ---------------------------------------------------------------- 客户端

@dataclass
class AuthResult:
    ok: bool
    msg: str


class ChaoxingClient:
    """学习通 Web 端接口客户端。

    会话cookie 持久化到 config_dir/session_cookies.json，跨进程复用免登录。
    """

    def __init__(self, config_dir: str | None = None,
                 phone: str | None = None, password: str | None = None,
                 timeout: float = TIMEOUT):
        if config_dir is None:
            config_dir = str(resolve_data_dir())
        self.config_dir = config_dir
        self.config_file = os.path.join(self.config_dir, "config.json")
        self.cookie_file = os.path.join(self.config_dir, "session_cookies.json")
        self.timeout = timeout
        self._explicit_phone = phone
        self._explicit_password = password
        self._login_checked_at = 0.0  # 登录探测缓存时间戳
        self._base_html: str | None = None   # 登录探测拉过的 /base 页（含 fid）
        self._courses_cache: list[dict] | None = None
        self._courses_cache_at = 0.0
        self._hw_cache: dict[tuple, tuple[float, dict]] = {}  # (courseid, clazzid) → (时刻, 数据)
        self._sched_full_cache: dict | None = None
        self._sched_full_cache_at = 0.0
        self.session = self._build_session()

    # ---------------- 会话与登录 ----------------

    def _build_session(self) -> requests.Session:
        """带 UA、重试策略与本地 cookie 的会话。"""
        s = requests.Session()
        s.headers.update({"User-Agent": UA})
        retry = Retry(total=2, backoff_factor=0.5,
                      status_forcelist=(429, 502, 503, 504),
                      allowed_methods=frozenset(["GET", "POST"]))
        adapter = HTTPAdapter(max_retries=retry)
        s.mount("https://", adapter)
        s.mount("http://", adapter)
        self._load_cookies(s)
        return s

    def _load_cookies(self, session: requests.Session) -> None:
        """从本地加载 cookie：支持保留 domain/path/secure 的列表格式，并向下兼容旧版扁平字典。"""
        if not os.path.exists(self.cookie_file):
            return
        try:
            with open(self.cookie_file, encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, list):
                for item in raw:
                    if isinstance(item, dict) and item.get("name") is not None:
                        session.cookies.set(
                            str(item["name"]),
                            "" if item.get("value") is None else str(item["value"]),
                            domain=str(item.get("domain") or ""),
                            path=str(item.get("path") or "/"),
                            secure=bool(item.get("secure", False)),
                        )
            elif isinstance(raw, dict):
                session.cookies.update(raw)
        except Exception:
            pass

    def _load_credentials(self) -> tuple[str | None, str | None]:
        """凭据来源：显式参数 > 环境变量 > config.json。"""
        phone = self._explicit_phone or os.environ.get("CHAOXING_PHONE")
        password = self._explicit_password or os.environ.get("CHAOXING_PASSWORD")
        if phone and password:
            return phone, password
        if os.path.exists(self.config_file):
            try:
                with open(self.config_file, encoding="utf-8") as f:
                    cfg = json.load(f)
                phone, password = cfg.get("phone"), cfg.get("password")
                # 手写 config.json 时手机号可能写成数字字面量（解析成 int），统一转字符串
                return (str(phone).strip() if phone is not None else None,
                        str(password) if password is not None else None)
            except Exception:
                pass
        return None, None

    def _save_cookies(self) -> None:
        try:
            cookies = [
                {"name": c.name, "value": c.value,
                 "domain": c.domain or "", "path": c.path or "/",
                 "secure": bool(c.secure)}
                for c in self.session.cookies
            ]
            atomic_write_json(self.cookie_file, cookies, private=True)
        except Exception:
            pass

    def login(self, phone: str | None = None, password: str | None = None) -> AuthResult:
        """账号密码登录；成功后 cookie 持久化并刷新登录探测缓存。"""
        if not phone or not password:
            phone, password = self._load_credentials()
        if not phone or not password:
            return AuthResult(False, "未提供凭据（config.json / 环境变量 / 参数均无）")
        r = self.session.post(
            URL_LOGIN,
            data={
                "fid": "-1",
                "uname": aes_encrypt(phone),
                "password": aes_encrypt(password),
                "refer": "https%3A%2F%2Fi.chaoxing.com",
                "t": "true",
                "forbidotherlogin": "0",
                "validate": "",
                "doubleFactorLogin": "0",
                "independentId": "0",
            },
            timeout=self.timeout,
        )
        try:
            body = r.json()
            ok = body.get("status") is True
            msg = body.get("msg2") or ("登录成功" if ok else "登录失败(账号密码错误或需验证码)")
        except Exception:
            ok, msg = False, "登录响应异常: " + r.text[:120]
        if ok:
            self._base_html = None
            self._courses_cache = None
            self._courses_cache_at = 0.0
            self._hw_cache = {}
            self._sched_full_cache = None
            self._sched_full_cache_at = 0.0
            self._save_cookies()
            self._login_checked_at = time.time()
        return AuthResult(ok, msg)

    def ensure_login(self, force: bool = False) -> AuthResult:
        """cookie 有效则直接用；否则用已配置凭据登录。force=True 跳过探测缓存。"""
        if not force and time.time() - self._login_checked_at < LOGIN_STATE_TTL:
            return AuthResult(True, "cookie 有效")
        try:
            r = self.session.get(URL_BASE, timeout=self.timeout)
            if not any(marker in r.url or marker in r.text for marker in LOGIN_MARKERS):
                self._login_checked_at = time.time()
                self._base_html = r.text   # fetch_courses 要用 fid，别二次请求同页
                return AuthResult(True, "cookie 有效")
        except Exception:
            pass
        try:
            res = self.login()
        except Exception as e:  # 断网/证书错误/超时：别把异常抛给 MCP 工具层
            return AuthResult(
                False,
                "自动登录请求失败：" + (" ".join(str(e).split())[:200]))
        if res.ok:
            return res
        return AuthResult(False, "未登录且自动登录失败：" + res.msg +
                                "（请调用 login 工具或检查 config.json）")

    # ---------------- HTTP（登录态失效自动重登一次） ----------------

    def _is_login_redirect(self, resp: requests.Response) -> bool:
        # allow_redirects=False 的响应（如下载拿 302）body 可能为空，得看 Location
        location = resp.headers.get("Location", "")
        return any(marker in resp.url or marker in location
                   or marker in resp.text for marker in LOGIN_MARKERS)

    def get(self, url: str, **kw) -> requests.Response:
        kw.setdefault("timeout", self.timeout)
        r = self.session.get(url, **kw)
        if self._is_login_redirect(r):
            res = self.ensure_login(force=True)
            if not res.ok:  # 重登失败就报错，别把登录页 HTML 当数据返回
                raise RuntimeError("登录态失效且重新登录失败：" + res.msg)
            r = self.session.get(url, **kw)
        return r

    def post(self, url: str, **kw) -> requests.Response:
        kw.setdefault("timeout", self.timeout)
        r = self.session.post(url, **kw)
        if self._is_login_redirect(r):
            res = self.ensure_login(force=True)
            if not res.ok:
                raise RuntimeError("登录态失效且重新登录失败：" + res.msg)
            r = self.session.post(url, **kw)
        return r

    # ---------------- 数据接口（返回结构化数据） ----------------

    def fetch_courses(self, refresh: bool = False) -> list[dict]:
        """我学的课程列表（带 5 分钟缓存；refresh=True 强制重新拉取）。"""
        now = time.time()
        if (not refresh and self._courses_cache is not None
                and now - self._courses_cache_at < COURSES_CACHE_TTL):
            return self._courses_cache
        # 复用登录探测拉过的 /base 页取 fid——同一条命令别对同一 URL 请求两次
        base = getattr(self, "_base_html", None) or self.get(URL_BASE).text
        m = (re.search(r'"fid"\s*:\s*"?(\d+)"?', base)
             or re.search(r"var fid = '(\d+)'", base))
        if not m:   # 以前兜底成作者学校的 427，别人的账号会静默查空课程
            raise RuntimeError(
                "无法从 /base 页面解析 fid（登录态可能已失效或页面改版）")
        fid = m.group(1)
        r = self.get(URL_COURSELIST, params={
            "courseType": 1, "courseFid": fid,
            "courseTeacherid": 0, "courseOrderBy": 0})
        self._courses_cache = parse_courses(r.text)
        self._courses_cache_at = now
        return self._courses_cache

    def find_course(self, keyword: str, clazzid: str = "") -> dict | None:
        """按课名关键词匹配一门课（精确同名优先，否则取第一个包含者）。

        若指定 clazzid，则优先按班号精确定位（同名多班选班用）；若同时给了
        keyword，仍允许空关键词仅凭 clazzid 定位，或两者同时匹配时精准命中。
        空串/纯空白且无 clazzid 直接返回 None——避免空串包含匹配静默选第一门课。
        """
        kw = str(keyword or "").strip()
        cid = str(clazzid or "").strip()
        if not kw and not cid:
            return None
        courses = self.fetch_courses()
        if cid:
            for c in courses:
                if str(c.get("clazzid", "")) == cid:
                    if kw and kw not in c["name"]:
                        return None
                    return c
            return None
        for c in courses:
            if kw == c["name"]:
                return c
        for c in courses:
            if kw in c["name"]:
                return c
        return None

    def fetch_course_page(self, c: dict) -> str:
        """课程中间页 HTML（stucoursemiddle），含 enc/openc/workEnc 等隐藏域。"""
        return self.get(URL_STUMIDDLE, params={
            "courseid": c["courseid"], "clazzid": c["clazzid"], "cpi": c["cpi"],
            "ismooc2": 1, "v": 2}).text

    def fetch_profile(self) -> dict:
        """个人资料：姓名/学号/学校/uid/fid/学期信息。"""
        base = getattr(self, "_base_html", None) or self.get(URL_BASE).text
        name = (re.search(r'aria-label="账号：([^"<]{1,20})"', base)
                or re.search(r"账号：([^<\s]{1,20})", base))
        school = re.search(r'id="siteName"[^>]*title="([^"]+)"', base)
        uid = re.search(r"var uid =\s*'?(\d+)'?", base)
        fid = (re.search(r'"fid"\s*:\s*"?(\d+)"?', base)
               or re.search(r"var fid = '(\d+)'", base))
        profile = {
            "name": name.group(1) if name else "?",
            "studentId": "",
            "school": school.group(1) if school else "?",
            "uid": uid.group(1) if uid else "?",
            "fid": fid.group(1) if fid else "?",
        }
        try:
            sid = parse_student_id(self.get(URL_ACCOUNT_MANAGE).text)
            if sid:
                profile["studentId"] = sid
        except Exception:
            pass
        try:
            cur = self.post(URL_SCHEDULE, data={}).json().get("data", {}).get("curriculum") or {}
            if cur.get("schoolYear"):
                profile["schoolYear"] = cur.get("schoolYear")
                profile["semester"] = cur.get("semester")
        except Exception:
            pass
        return profile

    def fetch_schedule(self, week: int | None = None) -> dict:
        """课表：{curriculum: {...}, lessons: [...]}。

        关键协议：getMyLessons 不带参数只返回"当前周"的课（每条的 weeks
        就是当前周数，不是全学期！），带 {"week": N} 才返回第 N 周的课。
        week=None 走默认（当前周）。

        另注意 dayOfWeek 为 1 基（1=周一 … 7=周日），服务端下发的 day
        字段（首周日期）可交叉验证。
        """
        data = {"week": week} if week else {}
        j = self.post(URL_SCHEDULE, data=data).json()
        if j.get("result") != 1:
            raise RuntimeError("课表接口返回失败: " + str(j.get("msg")))
        body = j.get("data") or {}
        return {"curriculum": body.get("curriculum") or {},
                "lessons": body.get("lessonArray") or []}

    def fetch_schedule_full(self, refresh: bool = False,
                            max_empty_streak: int = 4) -> dict:
        """全学期课表：逐周调 fetch_schedule(week) 合并同一节课的各周出现。

        每周响应里同一节课只会出现一次且 weeks=该周数，所以按
        (lessonId, dayOfWeek, beginNumber, length, 教室, 老师) 聚合，
        把周数压缩回 "1-16" 串；教室/老师中途变动的课会自然拆成多行。
        连续 max_empty_streak 周无课即认定学期结束，提前止损；
        结果缓存 10 分钟。
        """
        now = time.time()
        if not refresh and self._sched_full_cache is not None \
                and now - self._sched_full_cache_at < SCHEDULE_FULL_TTL:
            return self._sched_full_cache
        first_data = self.fetch_schedule()
        cur = first_data["curriculum"]
        cur_week = int(cur.get("realCurrentWeek") or cur.get("currentWeek") or 0)
        max_week = min(int(cur.get("maxWeek") or 25), 30)
        merged: dict[tuple, dict] = {}
        empty_streak = 0
        seen_any = False
        for w in range(1, max_week + 1):
            if cur_week and w == cur_week:
                lessons = first_data["lessons"]
            else:
                lessons = self.fetch_schedule(w)["lessons"]
            if not lessons:
                if seen_any:
                    empty_streak += 1
                    if empty_streak >= max_empty_streak:
                        break
                continue
            seen_any = True
            empty_streak = 0
            for les in lessons:
                key = (les.get("lessonId"), les.get("dayOfWeek"),
                       les.get("beginNumber"), les.get("length"),
                       les.get("location") or "", les.get("teacherName") or "",
                       les.get("name") or "")
                if key in merged:
                    merged[key]["_weeknums"].append(w)
                else:
                    item = dict(les)
                    item["_weeknums"] = [w]
                    merged[key] = item
        for item in merged.values():
            item["weeks"] = compress_weeks(item.pop("_weeknums"))
        result = {"curriculum": cur, "lessons": list(merged.values())}
        self._sched_full_cache = result
        self._sched_full_cache_at = now
        return result

    def fetch_materials(self, c: dict, folder_data_id: int = 0, folder_enc: str = "") -> list[dict]:
        """课程资料区文件列表（folder_data_id+folder_enc 下钻子文件夹）。"""
        params = {"courseid": c["courseid"], "clazzid": c["clazzid"],
                  "cpi": c["cpi"], "ut": "s"}
        if folder_data_id:
            params.update({"dataId": folder_data_id, "enc": folder_enc})
        r = self.get(URL_DATALIST, params=params)
        return parse_materials(r.text)

    def fetch_materials_recursive(self, c: dict, keyword: str,
                                  max_depth: int = 2) -> list[dict]:
        """资料区递归搜索：文件/文件夹名含 keyword（不分大小写）即命中。

        返回 [{path, type, name, data_id, enc}]，path 形如 "子目录/文件名"，
        上限 50 条；访问过的文件夹记 visited 防环。max_depth 为下钻层数
        （1=只看第一层）。
        """
        kw = keyword.strip().casefold()
        hits: list[dict] = []
        visited: set[tuple] = set()

        def walk(folder_id: int, enc: str, prefix: str, depth: int) -> None:
            if depth > max_depth or len(hits) >= 50:
                return
            key = (folder_id, enc)
            if key in visited:
                return
            visited.add(key)
            try:
                items = self.fetch_materials(c, folder_id, enc)
            except Exception:
                return  # 个别文件夹无权限不影响整体搜索
            for it in items:
                path = f"{prefix}{it['name']}"
                if kw in path.casefold() and len(hits) < 50:
                    hit = dict(it)
                    hit["path"] = path
                    hits.append(hit)
                if it["type"] == "afolder":
                    walk(it["data_id"], it["enc"], f"{path}/", depth + 1)

        walk(0, "", "", 1)
        return hits

    # ---------------- 反爬验证码（downloadData 9010 拦截的人工解除） ----------

    def fetch_antispider_captcha(self, save_path: str) -> bool:
        """把 9010 拦截页的验证码图片存到 save_path，供人工识读。

        只存图不识码——识别必须由人完成（反爬是防自动化滥用，
        程序自动 OCR 解码不在本工具的边界内）。
        取图后立即持久化 cookie：验证码与会话绑定，跨进程提交
        （如 xxt download 存图后带 --code 重跑）才对得上号。
        """
        import random
        t = random.randint(0, 2147483647)
        r = self.session.get(f"https://mooc1.chaoxing.com/processVerifyPng.ac?t={t}",
                             headers={"Referer": URL_ANTISPIDER}, timeout=self.timeout)
        self._save_cookies()
        if r.status_code != 200 or not r.content:
            return False
        with open(save_path, "wb") as f:
            f.write(r.content)
        return True

    def submit_antispider_captcha(self, code: str) -> bool:
        """提交人工输入的 4 位验证码。返回 True=校验通过（拦截解除）。"""
        r = self.session.post(
            "https://mooc1.chaoxing.com/html/processVerify.ac",
            data={"app": "0", "ucode": code.strip()},
            headers={"Referer": URL_ANTISPIDER,
                     "Origin": "https://mooc1.chaoxing.com"},
            timeout=self.timeout)
        # 校验通过返回非 9010 页；失败仍是同一个提示页（并换一张验证码）
        return not _is_antispider_text(r.text)

    @contextlib.contextmanager
    def _open_cdn_stream(self, url: str, headers: dict, max_redirects: int = 5):
        """安全流式请求 CDN 下载地址：逐跳校验 HTTPS 与公网地址，仅对超星/cldisk 域携 cookie。"""
        current = url
        for hop in range(max_redirects + 1):
            validate_https_url(current, block_private_ips=True)
            if is_antispider_location(current):
                raise RuntimeError(
                    "触发学习通反爬拦截（9010）：下载操作被要求人机验证。"
                    "解除方式：调用 fetch_antispider_captcha 取验证码图片，"
                    "人工识读后 submit_antispider_captcha(四位码)，再重试下载")
            host = urlsplit(current).hostname or ""
            is_cx = _is_host_in_domains(host, _CHAOXING_COOKIE_DOMAINS)
            temp_session = None if is_cx else requests.Session()
            try:
                req_headers = dict(headers)
                if temp_session is not None:
                    req_headers.setdefault("User-Agent", UA)
                sender = self.session if is_cx else temp_session
                cm = sender.get(current, headers=req_headers, allow_redirects=False,
                                stream=True, timeout=DOWNLOAD_TIMEOUT)
                with cm as resp:
                    if resp.status_code in (301, 302, 303, 307, 308):
                        loc = resp.headers.get("Location", "")
                        if not loc:
                            raise RuntimeError("下载跳转地址为空")
                        next_url = urljoin(current, loc)
                        if is_antispider_location(next_url):
                            raise RuntimeError(
                                "触发学习通反爬拦截（9010）：下载操作被要求人机验证。"
                                "解除方式：调用 fetch_antispider_captcha 取验证码图片，"
                                "人工识读后 submit_antispider_captcha(四位码)，再重试下载")
                        if hop >= max_redirects:
                            raise RuntimeError("下载重定向次数过多")
                        current = next_url
                        continue
                    yield resp
                    return
            finally:
                if temp_session is not None:
                    temp_session.close()

    def download_material(self, c: dict, data_id: int, save_dir: str,
                          filename: str = "") -> dict:
        """流式下载资料文件，返回 {path, size}。

        流程：downloadData 拿 302 签名 URL → 带 pan-yz Referer 请求 CDN
        （缺 Referer 会 403）→ 边下边写盘，不把大文件整个读进内存。
        学习通反爬（9010）拦截时抛 RuntimeError，提示里带人工验证码
        解除路径（fetch_antispider_captcha / submit_antispider_captcha）。
        """
        r = self.get(URL_DOWNLOAD, params={
            "dataId": data_id, "classId": c["clazzid"], "cpi": c["cpi"],
            "courseId": c["courseid"], "ut": "s"}, allow_redirects=False)
        if r.status_code != 302:
            raise RuntimeError(f"下载接口返回 {r.status_code}（dataId 可能不属于该课程）")
        cdn = r.headers.get("Location")
        if not cdn:
            raise RuntimeError("下载接口未返回 CDN 地址")
        cdn = urljoin(URL_DOWNLOAD, cdn)
        if is_antispider_location(cdn):
            raise RuntimeError(
                "触发学习通反爬拦截（9010）：下载操作被要求人机验证。"
                "解除方式：调用 fetch_antispider_captcha 取验证码图片，"
                "人工识读后 submit_antispider_captcha(四位码)，再重试下载")
        validate_https_url(cdn, block_private_ips=True)
        os.makedirs(save_dir, exist_ok=True)
        cd = ""
        total = 0
        last_status = 0
        import time as _t
        for attempt in (1, 2):   # CDN 偶发 202（限流）——歇一下重试一次
            with ChaoxingClient._open_cdn_stream(
                    self, cdn, {"Referer": "https://pan-yz.chaoxing.com/"}) as r2:
                last_status = r2.status_code
                if r2.status_code == 200:
                    cd = r2.headers.get("Content-Disposition", "")
                    fname = filename or parse_cd_filename(cd) or f"{data_id}.bin"
                    f = _open_download(save_dir, fname)
                    saved_path = f.name
                    try:
                        with f:
                            for chunk in r2.iter_content(chunk_size=65536):
                                if chunk:
                                    f.write(chunk)
                                    total += len(chunk)
                    except BaseException:
                        try:
                            os.remove(saved_path)
                        except OSError:
                            pass
                        raise
                    return {"path": saved_path, "size": total}
                if _is_antispider_text(_read_preview_text(r2, 4096)):
                    raise RuntimeError(
                        "触发学习通反爬拦截（9010）：下载操作被要求人机验证。"
                        "解除方式：调用 fetch_antispider_captcha 取验证码图片，"
                        "人工识读后 submit_antispider_captcha(四位码)，再重试下载")
            if attempt == 1:
                _t.sleep(1.5)
        raise RuntimeError(f"CDN 下载失败: HTTP {last_status}（连试两次；"
                           f"可能被限流，稍后再试）")

    @staticmethod
    def _parse_worklist_page(
        html: str,
    ) -> tuple[tuple[int, int] | None, list[tuple[str, str, str]], int]:
        """解析单页作业列表：返回 (progress, 作业条目, 总页数)，自动过滤互评入口。"""
        m_prog = re.search(r"<span>(\d+)/(\d+)</span>\s*</div>\s*</div>", html)
        progress = (int(m_prog.group(1)), int(m_prog.group(2))) if m_prog else None
        raw_items = re.findall(
            r'<li onclick="goTask\(this\);" data="([^"]+)"[\s\S]*?'
            r'<p class="overHidden2 fl">([^<]+)</p>[\s\S]*?<p class="status fl">([^<]*)</p>',
            html,
        )
        # 开启互评的课程会为每份作业额外插入 /work/eval-list 入口，不计入作业总数
        items = []
        for u, t, s in raw_items:
            raw_u = unquote(u)
            if "/work/eval-list" in urlsplit(raw_u).path:
                continue
            items.append((raw_u, t.strip(), s.strip()))
        scripts = "\n".join(re.findall(r"<script[\s\S]*?</script>", html, re.I))
        m_page = re.search(r"\bpageNum\s*:\s*(\d+)", scripts)
        total_pages = max(1, int(m_page.group(1))) if m_page else 1
        return progress, items, total_pages

    def fetch_homework(self, c: dict, refresh: bool = False) -> dict:
        """作业列表：{progress: (done,total)|None,
        items: [{index, title, status, url}]}，url 供 fetch_homework_detail 使用。

        作业列表的 enc 用课程页隐藏域 workEnc（页面 enc 不通用）。
        结果缓存 2 分钟（截止看板逐课连查、重复调用时免重拉），refresh=True 强制刷新。
        """
        key = (c["courseid"], c["clazzid"])
        now = time.time()
        cached = self._hw_cache.get(key)
        if not refresh and cached and now - cached[0] < HOMEWORK_CACHE_TTL:
            return cached[1]
        page = self.fetch_course_page(c)
        work_enc = hidden_value(page, "workEnc")
        openc = hidden_value(page, "openc")
        page_enc = hidden_value(page, "enc")
        if not work_enc:
            raise RuntimeError(
                "课程页未生成作业签名（workEnc），可能未开放作业功能；"
                "同名多班时可加 --clazzid 指定另一班（CLI），"
                "或换更完整的课名重试")
        base_params = {
            "courseId": c["courseid"], "classId": c["clazzid"], "cpi": c["cpi"],
            "ut": "s", "openc": openc, "enc": work_enc,
            "t": int(time.time() * 1000), "stuenc": page_enc, "isdisplaytable": 2}
        html = self.get(URL_WORKLIST, params=base_params).text
        if "没有此页面访问权限" in html:
            raise RuntimeError("作业页签名校验失败（动态 enc），请稍后重试")
        progress, items, total_pages = self._parse_worklist_page(html)
        for page_num in range(2, min(total_pages, 50) + 1):
            p_html = self.get(URL_WORKLIST, params={**base_params, "pageNum": page_num}).text
            if "没有此页面访问权限" in p_html:
                raise RuntimeError("作业页签名校验失败（动态 enc），请稍后重试")
            _, p_items, _ = self._parse_worklist_page(p_html)
            if not p_items:
                break
            items.extend(p_items)
        if (progress and len(items) != progress[1]) or (
                not items and not progress and not re.search(r"暂无(?:相关|任何)?作业|没有作业", strip_tags(html))):
            raise RuntimeError("无法核实完整作业列表。")
        result = {
            "progress": progress,
            "items": [{"index": i + 1, "title": t, "status": s, "url": u}
                      for i, (u, t, s) in enumerate(items)],
        }
        self._hw_cache[key] = (now, result)
        return result

    def fetch_homework_detail(self, c: dict, index: int) -> dict:
        """按列表序号取单份作业的详情（题量/满分/作答起止时间/得分）。

        详情 URL 来自作业列表条目的 data 属性（work/task 页，带独立 enc，
        复用列表接口返回的 url 即可，无需再拼签名）。
        """
        items = self.fetch_homework(c)["items"]
        if not 1 <= index <= len(items):
            raise IndexError(f"作业序号越界：该课程共 {len(items)} 份作业")
        item = items[index - 1]
        if not item["url"]:
            raise RuntimeError("该作业无详情链接（可能未开放）")
        safe_url = validate_https_url(item["url"], allowed_domains=("chaoxing.com",))
        detail = parse_homework_detail(self.get(safe_url).text)
        detail["index"] = index
        detail["status"] = item["status"]
        if not detail.get("title"):
            detail["title"] = item["title"]
        return detail

    def fetch_deadline_overview(self, course: str | None = None,
                                horizon_days: int = 90,
                                only_courses: set[str] | ManualTerm | None = None,
                                errors: list[str] | None = None, *,
                                refresh: bool = False, resume: bool = False
                                ) -> list[dict]:
        """全部（或 course 指定一门）课程的未完成作业 → 截止看板数据。

        截止时间只在作业详情页上，因此逐份请求详情页；为控制请求数，
        已完成/已提交（待批阅）的直接跳过，只对未提交的取详情。
        返回按"未来（近→远）→ 已过期（最久→最近）→ 截止未知"排序的行；
        horizon_days 只收未来 N 天内截止的（已过期与截止未知始终保留）。
        only_courses：课表名称集合或按课程与班级编号匹配的手选名单。
        errors：传入 list 时，拉取失败的课名会 append 进去——调用方
        （CLI/巡检）据此区分"真没作业"和"拉取失败"，不汇报就是漏交风险。
        refresh 单次强刷，resume 仅供用户确认解除限制后续查。中断抛出 ScanPaused，
        其中 rows 是部分结果。缓存摘要不保存签名链接，命中时 url 为空。
        """
        from .homework_scan import scan, ScanPaused
        if only_courses == set():
            return []

        def resolve(reader):
            if course and not isinstance(only_courses, ManualTerm):
                found = reader.find_course(course)
                if not found:
                    raise RuntimeError(f"未找到包含「{course}」的课程")
                courses = [found]
            else:
                courses = reader.fetch_courses()
            return filter_courses(courses, only_courses, course)
        today = datetime.now(_TZ_CN).date()
        horizon = today + timedelta(days=max(1, horizon_days))
        paused = None
        try:
            rows = scan(self, resolve, errors, refresh, resume)
        except ScanPaused as exc:
            paused, rows = exc, exc.rows
        for row in rows:
            row["deadline_dt"] = nearest_datetime_for(row["deadline"], today) if row["deadline"] else None

        def sort_key(r: dict):
            dt = r["deadline_dt"]
            if dt is None:
                return (2, datetime(9999, 12, 31))
            return (1 if dt.date() < today else 0, dt)

        rows.sort(key=sort_key)
        visible = [r for r in rows if r["deadline_dt"] is None or r["deadline_dt"].date() <= horizon]
        if paused:
            paused.rows = visible
            raise paused
        return visible

    def fetch_progress_overview(self, stop_check=None,
                                only_courses: set[str] | ManualTerm | None = None
                                ) -> list[dict]:
        """全部课程的章节任务点完成进度一览（逐课查询，逐课容错，
        未开放章节功能的课记 error 而不是让整个看板失败）。
        stop_check 返回 True 时尽快中止（退出程序时用）。
        only_courses：课表名称集合或手选名单。"""
        courses = filter_courses(self.fetch_courses(), only_courses)
        out: list[dict] = []
        for co in courses:
            if stop_check and stop_check():
                break
            row = {"course": co["name"], "done": None, "total": None, "error": None}
            try:
                data = self.fetch_chapters(co, with_nodes=False)
                if data["progress"]:
                    row["done"], row["total"] = data["progress"]
                else:
                    row["error"] = "无进度数据"
            except Exception as e:
                row["error"] = " ".join(str(e).split())[:60]
            out.append(row)
        return out

    def fetch_exams(self) -> list[list[str]]:
        """全校考试安排表（每行已去掉 HTML 标签的单元格文本）。"""
        r = self.get(URL_EXAMLIST)
        rows = []
        for row in re.findall(r'<tr[^>]*class="dataTr"[^>]*>([\s\S]*?)</tr>', r.text):
            tds = [html_mod.unescape(re.sub(r"<[^>]+>", "", td)).strip()
                   for td in re.findall(r"<td[^>]*>([\s\S]*?)</td>", row)]
            if len(tds) >= 9:
                rows.append(tds)
        return rows

    def fetch_chapters(self, c: dict, with_nodes: bool = True) -> dict:
        """章节与任务点进度：{progress: (done,total)|None,
        nodes: [(level, text)]，level 0=一级章 1=二级小节}。
        with_nodes=False 只取总进度（全课程进度总览用，跳过节点解析）。"""
        page = self.fetch_course_page(c)
        page_enc = hidden_value(page, "enc")
        openc = hidden_value(page, "openc")
        r = self.get(URL_CHAPTER, params={
            "courseid": c["courseid"], "clazzid": c["clazzid"], "cpi": c["cpi"],
            "enc": page_enc, "openc": openc, "fromMiddle": 1, "ut": "s",
            "t": int(time.time() * 1000)})
        html = r.text
        if "没有此页面访问权限" in html:
            raise RuntimeError("章节页签名校验失败，请稍后重试")
        progress = None
        m_prog = re.search(r"已完成任务点:\s*<span[^>]*>(\d+)</span>/(\d+)", html)
        if m_prog:
            progress = (int(m_prog.group(1)), int(m_prog.group(2)))
        if not with_nodes:
            return {"progress": progress, "nodes": []}
        nodes: list[tuple[int, str]] = []
        # 一级章节（带序号的大章）
        chapter_titles = {}
        for m in re.finditer(
                r'<div class="catalog_num fl"><span><i><em[^>]*>(\d+)</em></i></span></div>\s*'
                r'<div class="catalog_name newCatalog_name"[^>]*>\s*<a class="clicktitle">\s*'
                r'<span title="([^"]*)"', html):
            chapter_titles[m.start()] = (m.group(1), html_mod.unescape(m.group(2)))
        # 二级小节（chapter_item，含任务点状态）
        sections = []
        for m in re.finditer(r'<div class="chapter_item"[^>]*title="([^"]*)"', html):
            seg = html[m.start():m.start() + 2200]
            end = seg.find("</li>")
            seg = seg[:end] if end > 0 else seg
            num = re.search(r'<span class="catalog_sbar">([\d.]+)</span>', seg)
            if not num:
                continue  # 一级章节自身的 chapter_item 外壳
            if "icon_yiwanc" in seg:
                status = "已完成"
            else:
                mp = re.search(r'<span class="catalog_points_yi">(\d+)</span>', seg)
                status = f"{mp.group(1)}个待完成" if mp else (
                    "未开放" if "暂未开放" in seg else "无任务点")
            sections.append((m.start(), num.group(1),
                             html_mod.unescape(m.group(1)), status))
        # 按文档顺序合并
        events = [(pos, 0, f"{num}. {title}") for pos, (num, title) in chapter_titles.items()]
        events += [(pos, 1, f"   {num} {title} | {status}")
                   for pos, num, title, status in sections]
        nodes = [(lvl, text) for _, lvl, text in sorted(events)]
        return {"progress": progress, "nodes": nodes}

    def fetch_notices(self, limit: int = 20, unread_only: bool = False,
                      keyword: str = "", attachment_type: str = "") -> list[dict]:
        """通知中心列表（最多翻 5 页 ≈ 100 条，列表 content 字段就是全文，
        无需再请求详情页）。

        keyword 为客户端过滤（大小写不敏感，服务端 kw 参数实测无效）；
        unread_only=True 只留未读；attachment_type 可按附件类型过滤（如 work/exam/file）。
        """
        kw = (keyword or "").strip().casefold()
        att_filter = (attachment_type or "").strip().casefold()

        def match(it: dict) -> bool:
            # isread 是 '0'/'1' 字符串（'0'=未读）——裸真值判断会把未读
            # '0' 当真值全部滤掉，统一 str 化比较
            if unread_only and str(it.get("isread", "1")) != "0":
                return False
            if kw:
                hay = f"{it.get('title') or ''} {it.get('content') or ''}".casefold()
                if kw not in hay:
                    return False
            if att_filter:
                atts = parse_notice_attachments(it.get("attachment"))
                if not any(a["kind"].casefold() == att_filter for a in atts):
                    return False
            return True

        matched: list[dict] = []
        last_id = ""
        for _ in range(5):
            prev_last = last_id
            r = self.post(URL_NOTICELIST, data={
                "type": 0, "notice_type": 0, "lastValue": last_id, "sort": 0,
                "folderUUID": "", "kw": "", "startTime": "", "endTime": "",
                "gKw": "", "gName": "", "year": "", "tag": "", "fidsCode": "",
                "filterSenderPuids": "", "filterTags": ""})
            j = r.json()
            if not j.get("status"):
                raise RuntimeError("通知接口返回失败: " + str(j.get("msg") or j)[:120])
            data = j.get("notices") or {}
            page_items = data.get("list") or []
            matched.extend(it for it in page_items if match(it))
            last_id = data.get("lastGetId") or ""
            if (not page_items or data.get("lastPage") or len(matched) >= limit
                    or not last_id or last_id == prev_last):
                break
        return matched[:limit]

    def fetch_course_notices(self, c: dict) -> list[dict]:
        """某门课的课程公告/课程详情弹窗（mooc2-ans/mycourse/coursenotices）。"""
        r = self.get(URL_COURSE_NOTICES, params={
            "courseId": c["courseid"],
            "clazzId": c["clazzid"],
            "cpi": c["cpi"],
        })
        return parse_course_notices(r.text)

    def fetch_wrong_questions(self, c: dict, keyword: str = "",
                              qtype: str = "") -> list[dict]:
        """某门课的错题集（mooc2-ans/wrongque/page -> wrongque/data）。"""
        page = self.fetch_course_page(c)
        enc = hidden_value(page, "enc")
        openc = hidden_value(page, "openc")
        page_params = {
            "courseid": c["courseid"], "clazzid": c["clazzid"], "cpi": c["cpi"],
            "enc": enc, "openc": openc, "ut": "s", "t": int(time.time() * 1000),
        }
        wrong_page = self.get(URL_WRONG_PAGE, params=page_params)
        if "没有此页面访问权限" in wrong_page.text:
            raise RuntimeError("错题集页面签名校验失败，请稍后重试")
        stu_id = hidden_value(wrong_page.text, "stuId")
        r = self.post(URL_WRONG_DATA, data={
            "clazzid": c["clazzid"],
            "courseid": c["courseid"],
            "cpi": c["cpi"],
            "keyWord": (keyword or "").strip(),
            "topicArr": "",
            "type": (qtype or "").strip(),
            "stuId": stu_id,
        }, headers={"Referer": wrong_page.url})
        return parse_wrong_questions(r.text)

    def fetch_activities(self, c: dict, show_not_started: bool = False) -> list[dict]:
        """某门课的课堂活动列表（签到/随堂测验/投票/抢答等，纯 JSON 接口）。"""
        r = self.get(URL_ACTIVELIST, params={
            "fid": 0,
            "courseId": c["courseid"],
            "classId": c["clazzid"],
            "showNotStartedActive": 1 if show_not_started else 0,
        })
        try:
            j = r.json()
        except Exception as e:
            raise RuntimeError(f"课堂活动接口返回非 JSON：{e}") from None
        if j.get("result") != 1:
            raise RuntimeError("课堂活动接口返回失败: " + str(j.get("msg") or j)[:120])
        return parse_activities(j)

    def fetch_pan_files(self, folder_id: str = "", max_pages: int = 10) -> dict:
        """个人云盘文件列表：{where, total, folder_id, puid, items: [{kind,name,size,filesize,id,puid,encrypted_id}]}。

        encstr/rootdir 每次会话都变，需从云盘首页提取。自动翻页至取完或达 max_pages。
        """
        index = self.get(URL_PAN_INDEX).text
        encstr = re.search(r'const encstr = "([0-9a-f]+)"', index)
        rootdir = re.search(r'const rootdir = "(\d+)"', index)
        puid = re.search(r'const currentPuid = "(\d+)"', index)
        if not (encstr and rootdir and puid):
            raise RuntimeError("云盘首页解析失败（签名字段缺失）")
        parent = folder_id or rootdir.group(1)
        items = []
        total = 0
        page_size = 100
        for page in range(1, max(1, int(max_pages)) + 1):
            r = self.get(URL_PAN_LIST, params={
                "puid": puid.group(1), "shareid": 0, "parentId": parent,
                "page": page, "size": page_size, "enc": encstr.group(1),
                "filterType": "", "orderField": "", "orderType": ""},
                headers={"Referer": URL_PAN_INDEX})
            j = r.json()
            lst = j.get("list") or []
            total = j.get("totalCount", total or len(lst))
            for it in lst:
                if it.get("isfile"):
                    size = _safe_int(it.get("filesize"), 0)
                    size_h = f"{size / 1048576:.1f}MB" if size >= 1048576 else f"{size / 1024:.0f}KB"
                    items.append({
                        "kind": "file",
                        "name": it.get("name") or "?",
                        "size": size_h,
                        "filesize": size,
                        "id": str(it.get("id") or ""),
                        "puid": str(it.get("puid") or puid.group(1)),
                        "encrypted_id": str(it.get("encryptedId") or ""),
                    })
                else:
                    items.append({
                        "kind": "folder",
                        "name": it.get("name") or "?",
                        "size": None,
                        "filesize": 0,
                        "id": str(it.get("id") or ""),
                    })
            if len(lst) < page_size or len(items) >= total:
                break
        return {"where": "根目录" if not folder_id else f"文件夹 {folder_id}",
                "folder_id": parent,
                "puid": puid.group(1),
                "total": total or len(items),
                "items": items}

    def download_pan_file(self, file_id: str, save_dir: str,
                          folder_id: str = "", filename: str = "") -> dict:
        """下载个人云盘单个文件（<500MB，流式写盘 + 防覆盖）。"""
        fid = str(file_id or "").strip()
        if not fid:
            raise RuntimeError("请提供云盘文件 id")
        listing = self.fetch_pan_files(folder_id)
        hit = next((it for it in listing["items"] if str(it.get("id")) == fid), None)
        if not hit:
            raise RuntimeError(f"在{listing['where']}中未找到云盘条目 {fid}")
        if hit["kind"] != "file":
            raise RuntimeError("云盘文件夹不支持 Web 直下，请下钻后下载单个文件")
        if hit.get("filesize", 0) >= 500 * 1024 * 1024:
            raise RuntimeError("超过 500MB 的云盘文件官方限制仅支持客户端下载")

        params = {
            "fleid": hit["id"],
            "puid": hit.get("puid") or listing["puid"],
            "currentFolderId": listing["folder_id"],
            "p_auth_token": "",
            "encryptedId": hit.get("encrypted_id") or "",
            "auditRecordIdEnc": "",
        }
        def _consume_pan_response(r):
            if r.status_code != 200:
                snippet = _read_preview_text(r, 4096)
                if "antispider" in snippet.lower() or "验证码" in snippet:
                    raise RuntimeError("触发学习通 9010 反爬拦截（人机验证）")
                raise RuntimeError(f"云盘下载失败 HTTP {r.status_code}")
            ct = (r.headers.get("Content-Type") or "").lower()
            if "text/html" in ct:
                snippet = _read_preview_text(r, 4096)
                if "antispider" in snippet.lower() or "验证码" in snippet:
                    raise RuntimeError("触发学习通 9010 反爬拦截（人机验证）")
                raise RuntimeError("云盘下载返回了网页而非文件（可能需客户端或已失效）")
            raw_name = filename or parse_cd_filename(r.headers.get("Content-Disposition", "")) or hit["name"]
            os.makedirs(save_dir, exist_ok=True)
            size = 0
            written_path = ""
            try:
                with _open_download(save_dir, raw_name) as f:
                    written_path = f.name
                    for chunk in r.iter_content(chunk_size=65536):
                        if chunk:
                            size += len(chunk)
                            if size > _MAX_PAN_DOWNLOAD_BYTES:
                                raise RuntimeError("云盘文件实际大小超过 500MB，已中止下载")
                            f.write(chunk)
            except BaseException:
                if written_path:
                    try:
                        os.remove(written_path)
                    except OSError:
                        pass
                raise
            return {"path": written_path, "size": size, "name": os.path.basename(written_path)}

        r0 = self.session.get(
            URL_PAN_DOWNLOAD, params=params,
            headers={"Referer": URL_PAN_INDEX},
            allow_redirects=False, stream=True, timeout=DOWNLOAD_TIMEOUT)
        try:
            if r0.status_code in (301, 302, 303, 307, 308):
                loc = r0.headers.get("Location", "")
                if not loc:
                    raise RuntimeError("云盘下载跳转地址为空")
                target = urljoin(URL_PAN_DOWNLOAD, loc)
                if is_antispider_location(target):
                    raise RuntimeError(
                        "触发学习通 9010 反爬拦截（人机验证），请先在浏览器完成验证或稍后重试")
                r0.close()
                with ChaoxingClient._open_cdn_stream(
                        self, target, {"Referer": URL_PAN_INDEX}) as r:
                    return _consume_pan_response(r)
            return _consume_pan_response(r0)
        finally:
            r0.close()
