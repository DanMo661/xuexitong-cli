# -*- coding: utf-8 -*-
"""xuexitong-cli（短命令 xxt）—— 学习通命令行。

定位：像 bili-cli 之于 B 站——在终端里查课表 / 作业截止 / 考试 / 通知 /
任务点 / 资料下载，不打开浏览器。协议层复用 xuexitong_mcp.client，
凭据走同一个 config.json；本学期课表默认缓存到本地 store.json
（没有就现场全学期拉取）。

用法示例：
  xxt login                     # 登录并保存会话 cookie（支持 --phone/--password）
  xxt status                    # 本机状态（缓存/凭据，零网络；--probe 真探测登录）
  xxt refresh                   # 强制刷新全学期课表缓存（store.json）
  xxt digest                    # 今日简报（课表 + 下节课 + 近期截止 + 通知；--offline 零网络）
  xxt today                     # 今天有什么课
  xxt next                      # 下一节课（含倒计时，跨天跨周找）
  xxt week 12 / week --grid     # 第 12 周课表 / 终端课表网格图
  xxt hw                        # 待交作业截止看板（本学期；--days 限未来 N 天）
  xxt hw --course 数字信号        # 只看一门课的作业
  xxt hw-ls 数字信号 / hw-info 数字信号 1  # 单门课作业列表 / 单份作业详情
  xxt hw-questions 数字信号 1 --images ./figures  # 查看题干并保存题图
  xxt active 数字信号             # 课堂活动（签到/随堂测验/投票/抢答记录；--ongoing 只看进行中）
  xxt course-notice 数字信号      # 课程公告 / 课程介绍弹窗
  xxt wrong 数字信号              # 课程错题集（--kw 关键词过滤）
  xxt exam / notice / progress  # 考试 / 通知（--kw 关键词 / --type 附件类型）/ 任务点
  xxt chapters 数字信号处理       # 章节任务点明细（哪章还没刷完）
  xxt materials 数字信号处理 --find 实验
  xxt download 数字信号处理 --find 实验 --dir D:\\dst
  xxt pan / pan-dl <文件id>      # 个人云盘列表 / 单文件下载（<500MB）
  xxt ics -o 课表.ics

行为约定：管道/重定向时查询命令自动切 --json（XXT_TABLE=1 强制表格）；
NO_COLOR/FORCE_COLOR 控制颜色；退出码 0 成功 / 1 一般错 / 2 未登录 /
3 触发 9010 反爬 / 130 Ctrl+C。
"""
from __future__ import annotations

import argparse
import ctypes
import datetime as dt
import json
import os
import re
import sys
import unicodedata
from pathlib import Path

from . import term

# ---------------------------------------------------------------- 终端基础

_RESET = "\033[0m"
_ANSI_RE = re.compile(r"\033\[[0-9;]*m")
# 深浅终端双高对比语义色（避免标准 ANSI 33 在浅底终端惨黄难辨）
_CODES = {
    "red": "31",
    "green": "32",
    "yellow": "38;5;166",
    "amber": "38;5;166",
    "blue": "34",
    "magenta": "35",
    "cyan": "38;5;31",
    "gray": "90",
    "bold": "1",
    "dim": "2",
}


def _c(text, *styles):
    if not _COLOR:
        return str(text)
    codes = [_CODES[s] for s in styles if s and s in _CODES]
    if not codes:
        return str(text)
    return "".join(f"\033[{code}m" for code in codes) + str(text) + _RESET


def _char_width(ch: str) -> int:
    if unicodedata.combining(ch) or unicodedata.category(ch) in ("Mn", "Me", "Cf"):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def _w(s: str) -> int:
    """显示宽度（剥离 ANSI 色码，东亚宽字符 2 / 组合字符 0 / 其他 1）。"""
    plain = _ANSI_RE.sub("", str(s))
    return sum(_char_width(ch) for ch in plain)


def _clip(s: str, width: int) -> str:
    """按显示宽度截断加省略号，超长课名别把表格顶穿。"""
    s = str(s)
    if _w(s) <= width:
        return s
    out, used = [], 0
    limit = max(0, width - 2)
    for ch in s:
        cw = _char_width(ch)
        if used + cw > limit:
            break
        out.append(ch)
        used += cw
    return "".join(out) + "…"


def _pad(s: str, width: int, right: bool = True) -> str:
    gap = max(0, width - _w(s))
    return s + " " * gap if right else " " * gap + s


def _row(cells, widths):
    return "  ".join(_pad(c, w) for c, w in zip(cells, widths)).rstrip()


def _progress_bar(done: int, total: int, width: int = 16,
                  fill_style: str = "green") -> str:
    """精致细进度条（━ 已完成 / ─ 未完成）。"""
    ratio = max(0.0, min(1.0, done / max(total, 1)))
    filled = round(ratio * width)
    return _c("━" * filled, fill_style) + _c("─" * (width - filled), "gray")


_COLOR = sys.stdout.isatty()


def _setup_console() -> None:
    global _COLOR
    try:  # Windows 控制台开 ANSI；GBK 控制台换 UTF-8 输出防炸
        kernel32 = ctypes.windll.kernel32
        h = kernel32.GetStdHandle(-11)
        mode = ctypes.c_uint32()
        if kernel32.GetConsoleMode(h, ctypes.byref(mode)):
            kernel32.SetConsoleMode(h, mode.value | 0x0004)
    except Exception:
        pass
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    # 颜色开关：NO_COLOR/FORCE_COLOR 标准环境变量（https://no-color.org）
    import os
    if os.environ.get("NO_COLOR"):
        _COLOR = False
    elif os.environ.get("FORCE_COLOR"):
        _COLOR = True


# ---------------------------------------------------------------- 公共数据

def _client():
    from .client import ChaoxingClient
    return ChaoxingClient()


def _data_dir() -> Path:
    """统一数据目录（优先 XXT_HOME，与 ChaoxingClient 一致，不写 site-packages）。"""
    from .client import resolve_data_dir
    return resolve_data_dir()


def _login_or_die(cli) -> None:
    r = cli.ensure_login()
    if not r.ok:
        # 服务端文案带"请调用 login 工具"——那是 MCP 的话术，CLI 用户没有
        msg = str(r.msg).replace("（请调用 login 工具或检查 config.json）",
                                 "").replace("（）", "")
        _stderr(f"登录失败：{msg}".rstrip("：: "))
        print("凭据：config.json（phone/password）或环境变量 "
              "CHAOXING_PHONE / CHAOXING_PASSWORD（与 MCP 共用）",
              file=sys.stderr)
        raise SystemExit(2)


def _cached_schedule(max_age_h: float | None = None,
                     path: Path | None = None) -> dict | None:
    """本地课表缓存（全学期 + 节次表 + 学期锚点），零网络。

    max_age_h 给定时要求 saved_at 距今不超龄；默认不设时效上限
    （全学期缓存自带 firstWeekDate，教学周由日期动态推导）。
    path 供单测注入临时 store.json。
    """
    store = path or (_data_dir() / "store.json")
    try:
        d = json.loads(store.read_text(encoding="utf-8"))
        sc = d.get("schedule_cache") or {}
        if not sc.get("lessons"):
            return None
    except Exception:
        return None
    if max_age_h is not None:
        try:
            saved = dt.datetime.fromisoformat(sc.get("saved_at"))
        except (TypeError, ValueError):
            return None
        if (dt.datetime.now() - saved).total_seconds() > max_age_h * 3600:
            return None
    return sc


def _term_schedule(cli) -> dict:
    """全学期课表：优先缓存，否则现场拉（冷启动 20+ 请求，十几秒）。

    冷拉结果回写 store.json 的 schedule_cache，第二次起零网络；
    RMW 只动这一个键，原子落盘，失败静默。
    """
    sc = _cached_schedule()
    if sc is not None:
        return sc
    sc = cli.fetch_schedule_full()
    try:
        from .client import atomic_write_json
        store = _data_dir() / "store.json"
        d = json.loads(store.read_text(encoding="utf-8")) \
            if store.exists() else {}
        sc["saved_at"] = dt.datetime.now().isoformat(timespec="seconds")
        d["schedule_cache"] = sc
        atomic_write_json(store, d)
    except Exception:
        pass
    return sc


def _active_names(sc: dict) -> set[str]:
    # 空串是"任何课名都包含它"的通配符，必须剔除
    return {n for n in ((l.get("name") or "").strip()
                        for l in sc.get("lessons", [])) if n}


def _stderr(msg) -> None:
    print(_c(msg, "red"), file=sys.stderr)


def _term_start(sc: dict):
    from .client import ms_to_date
    fw = (sc.get("curriculum") or {}).get("firstWeekDate")
    return ms_to_date(int(fw)) if fw else None


def _current_week(sc: dict, today: dt.date) -> int:
    """由 firstWeekDate 推今天的教学周（缓存里的 realCurrentWeek 是存盘时
    的值，缓存越周会错；日期推导永远对），异常时回退服务端周数。"""
    from .client import ms_to_date
    fw = (sc.get("curriculum") or {}).get("firstWeekDate")
    if fw:
        w = (today - ms_to_date(int(fw))).days // 7 + 1
        maxw = int(sc.get("curriculum", {}).get("maxWeek") or 0)
        if w >= 1 and (not maxw or w <= maxw):
            return w
    cur = sc.get("curriculum", {})
    return int(cur.get("realCurrentWeek") or cur.get("currentWeek") or 0)


# ---------------------------------------------------------------- JSON 输出

def _jdt(d) -> str | None:
    """datetime → "YYYY-MM-DD HH:MM"（None 透传），--json 统一时间格式。"""
    return f"{d:%Y-%m-%d %H:%M}" if d else None


def _print_json(items) -> None:
    print(json.dumps(items, ensure_ascii=False, indent=2))


# ---------------------------------------------------------------- 命令

def cmd_login(a) -> int:
    """显式登录并持久化会话 cookie。"""
    cli = _client()
    try:
        r = cli.login(a.phone or None, a.password or None)
    except Exception as e:
        if a.json:
            _print_json({"ok": False, "msg": str(e)})
            return 2
        _stderr(f"登录失败：{e}")
        return 2
    name = ""
    if r.ok:
        try:
            name = cli.fetch_profile().get("name") or ""
        except Exception:
            pass
    if a.json:
        _print_json({"ok": bool(r.ok), "msg": r.msg, "name": name or None})
        return 0 if r.ok else 2
    if r.ok:
        who = f"（{name}）" if name else ""
        print(_c(f"登录成功{who}：{r.msg}", "green"))
        return 0
    _stderr(f"登录失败：{r.msg}")
    return 2


def cmd_refresh(a) -> int:
    """强制重新拉取全学期课表并写入本地 store.json 缓存。"""
    from .client import atomic_write_json
    cli = _client()
    _login_or_die(cli)
    cli._sched_full_cache = None
    cli._sched_full_cache_at = 0.0
    sc = cli.fetch_schedule_full()
    if not (sc.get("lessons") or []):
        msg = "服务端返回空课表，为保护已有本地缓存未覆写 store.json"
        if a.json:
            _print_json({"ok": False, "msg": msg, "lessons": 0})
            return 1
        _stderr(msg)
        return 1
    store = _data_dir() / "store.json"
    d = {}
    if store.exists():
        try:
            d = json.loads(store.read_text(encoding="utf-8"))
        except Exception:
            d = {}
    sc["saved_at"] = dt.datetime.now().isoformat(timespec="seconds")
    d["schedule_cache"] = sc
    atomic_write_json(store, d)
    week = _current_week(sc, dt.date.today())
    ts = _term_start(sc)
    info = {
        "ok": True,
        "saved_at": sc["saved_at"],
        "lessons": len(sc.get("lessons") or []),
        "week": week,
        "term_start": f"{ts:%Y-%m-%d}" if ts else None,
        "store": str(store),
    }
    if a.json:
        _print_json(info)
        return 0
    print(_c("课表缓存已刷新 ✓", "green"),
          _c(f"{info['lessons']} 节课 · 第 {week} 周 · {store}", "dim"))
    return 0


def cmd_whoami(a) -> int:
    cli = _client()
    _login_or_die(cli)
    p = cli.fetch_profile()
    if a.json:
        _print_json({"name": p.get("name"), "studentId": p.get("studentId") or "",
                     "school": p.get("school"), "uid": p.get("uid"),
                     "fid": p.get("fid"), "schoolYear": p.get("schoolYear"),
                     "semester": p.get("semester")})
        return 0
    print(_row(["姓名", p.get("name", "?")], [8, 40]))
    if p.get("studentId"):
        print(_row(["学号", p.get("studentId")], [8, 40]))
    print(_row(["学校", p.get("school", "?")], [8, 40]))
    print(_row(["uid", p.get("uid", "?")], [8, 40]))
    if p.get("fid"):
        print(_row(["fid", p.get("fid")], [8, 40]))
    if p.get("schoolYear"):
        print(_row(["学期", f"{p['schoolYear']} 第 {p.get('semester', '?')} 学期"], [8, 40]))
    return 0


def cmd_status(a) -> int:
    """本机状态一览：默认零网络（缓存年龄/凭据配置/学期锚点）。"""
    root = _data_dir()
    xxt_home = os.environ.get("XXT_HOME") or ""
    env_cred = bool(os.environ.get("CHAOXING_PHONE")
                    and os.environ.get("CHAOXING_PASSWORD"))
    cfg_path = root / "config.json"
    sc = _cached_schedule()
    info: dict = {
        "root": str(root),
        "xxt_home": xxt_home or None,
        "config_path": str(cfg_path),
        "config": cfg_path.exists(),
        "env_credentials": env_cred,
    }
    ck = root / "session_cookies.json"
    info["cookies"] = ck.exists()
    if ck.exists():
        try:
            info["cookies_age_h"] = round(
                (dt.datetime.now() - dt.datetime.fromtimestamp(ck.stat().st_mtime)).total_seconds() / 3600, 1)
        except OSError:
            pass
    if sc:
        today = dt.date.today()
        info["schedule_cache"] = sc.get("saved_at")
        info["week"] = _current_week(sc, today)
        ts = _term_start(sc)
        info["term_start"] = f"{ts:%Y-%m-%d}" if ts else None
        info["lessons"] = len(sc.get("lessons") or [])
    if a.probe:
        cli = _client()
        r = cli.ensure_login()
        info["login_ok"] = bool(r.ok)
        if r.ok:
            p = cli.fetch_profile()
            info["name"] = p.get("name")
    if a.json:
        _print_json(info)
        return 0
    print(_c("xuexitong-cli 状态", "bold"))
    dir_s = f"{root}" + (_c("  [XXT_HOME]", "cyan") if xxt_home else "")
    print(_row(["数据目录", dir_s], [18, 56]))
    if env_cred and info["config"]:
        cred_s = _c("环境变量 + config.json ✓", "green")
    elif env_cred:
        cred_s = _c("环境变量 CHAOXING_PHONE/PASSWORD ✓", "green")
    elif info["config"]:
        cred_s = _c(f"已配置 ✓ ({cfg_path})", "green")
    else:
        cred_s = _c(f"缺失（未设环境变量，且无 {cfg_path}）", "yellow")
    print(_row(["登录凭据", cred_s], [18, 56]))
    ck_s = _c("无（首次登录会生成）", "dim")
    if info.get("cookies"):
        ck_s = f"存在（{info.get('cookies_age_h', '?')} 小时前保存）"
    print(_row(["会话 cookies", ck_s], [18, 56]))
    if sc:
        print(_row(["课表缓存", f"{info.get('lessons', 0)} 节课，存于 {info.get('schedule_cache')}"], [18, 56]))
        print(_row(["当前教学周", f"第 {info.get('week', '?')} 周（学期始 {info.get('term_start')}）"], [18, 56]))
    else:
        print(_row(["课表缓存", "无（跑一次 today/week 自动建立）"], [18, 56]))
    if "login_ok" in info:
        probe_s = (_c("OK：" + str(info.get("name")), "green")
                   if info["login_ok"] else _c("失败", "red"))
        print(_row(["登录探测", probe_s], [18, 56]))
    else:
        print(_c("  （--probe 可真探测登录态，默认零网络）", "dim"))
    return 0


def cmd_term(a) -> int:
    """管理本账号的本学期手选名单。"""
    cli = _client()
    _login_or_die(cli)
    result = term.manage(cli, a.action, getattr(a, "indices", None))
    if a.json:
        _print_json(result)
    elif a.action == "clear":
        print(result["message"])
    else:
        print("★ 手选课程" if result["source"] == "manual" else "尚未手选，使用默认筛选")
        for row in result["courses"]:
            mark = "★" if row["selected"] else " "
            print(f"{row['index']:>3} {mark} {row['name']} | {row['teacher']} | 班号 {row['clazzid']}")
        if result["missing"]:
            _stderr(f"有 {result['missing']} 门手选课程已失效，请重新设置或清空。")
    return 0


def cmd_courses(a) -> int:
    cli = _client()
    _login_or_die(cli)
    sc = _cached_schedule()
    manual = term.load(cli)
    names = _active_names(sc) if sc is not None else set()
    rows = cli.fetch_courses()

    def active(c):
        return term.key(c) in manual.keys if manual else c["name"] in names

    if a.json:
        _print_json([
            {"name": c["name"], "teacher": c.get("teacher") or "",
             "courseid": c["courseid"], "clazzid": c["clazzid"],
             "active": active(c)}
            for c in rows])
        return 0
    active_cnt = sum(1 for c in rows if active(c))
    hint = f"本学期 {active_cnt} 门，★=课表内" if sc is not None else "无课表缓存，运行 xxt refresh 可标出本学期 ★"
    if manual:
        hint = f"本学期 {active_cnt} 门，★=手选"
    print(_c(f"共 {len(rows)} 门课（{hint}）", "dim"))
    has_teacher = any(c.get("teacher") for c in rows)
    header = f"  {_pad('课程', 34)}"
    if has_teacher:
        header += _pad("任课老师", 16)
    header += " courseid/clazzid"
    print(_c(header, "bold"))
    print(_c("─" * (69 if has_teacher else 53), "dim"))
    for c in rows:
        star = active(c)
        tag = _c("★", "green") if star else " "
        line = f"{tag} {_pad(_clip(c['name'], 32), 34)}"
        if has_teacher:
            line += _pad(_clip(c.get("teacher") or "", 16), 16)
        # 固定空格分隔：teacher 恰好填满 16 宽时 _pad 补 0 空格会与 ID 粘连
        line += " " + _c(f"{c['courseid']}/{c['clazzid']}", "dim")
        print(line)
    return 0


def _lesson_times(sc: dict):
    from .client import parse_section_times
    return parse_section_times(
        (sc.get("curriculum") or {}).get("lessonTimeConfigArray"))


def _day_rows(lessons, times, monday: dt.date):
    """一周课程 → [(dayIdx, 开始时刻, 结束, 课名, 地点, 老师)]。"""
    out = []
    for l in lessons:
        dow = int(l.get("dayOfWeek") or 1)
        begin = int(l.get("beginNumber") or 1)
        length = int(l.get("length") or 1)
        if not 1 <= dow <= 7 or begin < 1 or begin > len(times):
            continue
        day = monday + dt.timedelta(days=dow - 1)
        s = dt.datetime.combine(day, times[begin - 1][0])
        e = dt.datetime.combine(
            day, times[min(begin + length - 2, len(times) - 1)][1])
        out.append((dow, s, e, l.get("name") or "?",
                    l.get("location") or "", l.get("teacherName") or ""))
    out.sort(key=lambda r: (r[0], r[1]))
    return out


def cmd_today(a) -> int:
    sc = _cached_schedule()
    if sc is None:   # 首次无缓存时拉取全学期并回写 store.json，后续零网络
        cli = _client()
        _login_or_die(cli)
        sc = _term_schedule(cli)
    today = dt.date.today()
    # 全学期缓存按日期推教学周（realCurrentWeek 是存盘时的值会过期）；
    # 单周回退格式在 _current_week 内部回退到服务端周数
    week = _current_week(sc, today)
    rows = _today_rows(sc)
    if a.json:
        now = dt.datetime.now()
        _print_json([
            {"start": _jdt(s), "end": _jdt(e), "name": name,
             "location": loc, "teacher": tea,
             "state": "进行中" if s <= now <= e else ("已结束" if e < now else "未开始")}
            for _, s, e, name, loc, tea in rows])
        return 0
    wd = "一二三四五六日"[today.weekday()]
    now = dt.datetime.now()
    done_cnt = sum(1 for _, s, e, *_ in rows if e < now)
    left_cnt = len(rows) - done_cnt
    summary = (f" · 共 {len(rows)} 节（已结束 {done_cnt} · 剩余 {left_cnt}）"
               if rows else "")
    print(_c(f"{today:%Y-%m-%d} 周{wd}", "bold"),
          _c(f"第 {week} 教学周", "cyan") + _c(summary, "dim"))
    if not rows:
        print(_c("今天没有课 ✓", "green"))
        return 0
    widths = [11, 30, 18, 10]
    print(_c(_row(["时间", "课程", "教室", "老师"], widths) + "  状态", "dim"))
    print(_c("─" * 82, "dim"))
    for _, s, e, name, loc, tea in rows:
        if s <= now <= e:
            span = max(1.0, (e - s).total_seconds())
            pct = int(max(0, min(100, (now - s).total_seconds() / span * 100)))
            state = (_c("进行中", "green") + " "
                     + _progress_bar(pct, 100, width=8, fill_style="green")
                     + _c(f" {pct}%", "dim"))
        elif e < now:
            state = _c("已结束", "gray")
        else:
            state = _c("未开始", "dim")
        print(_row([f"{s:%H:%M}-{e:%H:%M}", _clip(name, 28),
                    _clip(loc, 16), _clip(tea, 10)], widths) + "  " + state)
    return 0


def _today_rows(sc: dict):
    """今天的课行（_day_rows 同构），供 today/next 复用。"""
    from .client import ms_to_date, expand_weeks
    cur = sc.get("curriculum", {})
    today = dt.date.today()
    week = _current_week(sc, today)
    lessons = [l for l in sc.get("lessons", [])
               if not l.get("weeks") or week in expand_weeks(l["weeks"])]
    fw = cur.get("firstWeekDate")
    monday = ms_to_date(int(fw)) + dt.timedelta(days=(week - 1) * 7) if fw \
        else today - dt.timedelta(days=today.weekday())
    times = _lesson_times(sc)
    return [r for r in _day_rows(lessons, times, monday)
            if r[1].date() == today]


def _fmt_countdown(minutes: int) -> str:
    """分钟数 → 人话倒计时（89→"1 小时 29 分"）。"""
    if minutes < 60:
        return f"{minutes} 分钟"
    if minutes < 1440:
        h, m = divmod(minutes, 60)
        return f"{h} 小时 {m} 分" if m else f"{h} 小时"
    d, m = divmod(minutes, 1440)
    h = m // 60
    return f"{d} 天 {h} 小时" if h else f"{d} 天"


def _next_lesson(sc: dict, now: dt.datetime, horizon_days: int = 14):
    """从现在起 14 天内的下一节课（跨天跨周；全学期缓存零网络）。

    返回 (days_ahead, start, end, name, location, teacher) 或 None。
    """
    from .client import ms_to_date, expand_weeks
    cur = sc.get("curriculum", {})
    today = now.date()
    base_week = _current_week(sc, today)
    if base_week < 1:
        return None
    fw = cur.get("firstWeekDate")
    times = _lesson_times(sc)
    for off in range(0, horizon_days + 1):
        day = today + dt.timedelta(days=off)
        week = base_week + (off + today.weekday()) // 7
        monday = ms_to_date(int(fw)) + dt.timedelta(days=(week - 1) * 7) \
            if fw else day - dt.timedelta(days=day.weekday())
        lessons = [l for l in sc.get("lessons", [])
                   if not l.get("weeks") or week in expand_weeks(l["weeks"])]
        rows = [r for r in _day_rows(lessons, times, monday)
                if r[1].date() == day and r[1] > now]
        if rows:
            _, s, e, name, loc, tea = rows[0]
            return off, s, e, name, loc, tea
    return None


def cmd_next(a) -> int:
    sc = _cached_schedule()
    if sc is None:
        cli = _client()
        _login_or_die(cli)
        sc = _term_schedule(cli)
    now = dt.datetime.now()
    hit = _next_lesson(sc, now)
    if a.json:
        if not hit:
            _print_json(None)
            return 0
        off, s, e, name, loc, tea = hit
        _print_json({"name": name, "start": _jdt(s), "end": _jdt(e),
                     "location": loc, "teacher": tea, "daysAhead": off,
                     "minutesLeft": int((s - now).total_seconds() // 60)})
        return 0
    if not hit:
        print(_c("未来两周没有课（假期/课表未排）✓", "green"))
        return 0
    off, s, e, name, loc, tea = hit
    when = "今天" if off == 0 else ("明天" if off == 1 else f"{off} 天后")
    wd = "一二三四五六日"[s.weekday()]
    line = (f"{_c(name, 'bold')}  {s:%H:%M}-{e:%H:%M}"
            f"（{when} 周{wd} {s:%m/%d}）")
    tail = " · ".join(x for x in (loc, tea) if x)
    if tail:
        line += f" · {tail}"
    print(line)
    print("还有 " + _c(_fmt_countdown(
        int((s - now).total_seconds() // 60)), "cyan"))
    return 0


def cmd_week(a) -> int:
    # 参数校验先于登录探测与缓存读取：错周次绝不触发网络请求
    if a.week is not None and a.week < 1:
        _stderr("周数从 1 开始")
        return 1
    # 缓存命中就不发登录探测（today/next 同款零网络路径）
    sc = _cached_schedule()
    if sc is None:
        cli = _client()
        _login_or_die(cli)
        sc = _term_schedule(cli)   # 冷拉并回写缓存
    cur = sc.get("curriculum", {})
    from .client import ms_to_date
    # 缺省周与 today/next 同哲学：日期推导，不吃存盘时的 realCurrentWeek 旧值
    today = dt.date.today()
    cur_week = _current_week(sc, today) or 1
    week = a.week or cur_week
    maxw = int(cur.get("maxWeek") or 0)
    if maxw and a.week is not None and a.week > maxw:
        _stderr(f"这个学期只有 {maxw} 周（当前第 {cur_week} 周）")
        return 1
    fw = cur.get("firstWeekDate")
    monday = ms_to_date(int(fw)) + dt.timedelta(days=(week - 1) * 7) if fw \
        else dt.date.today() - dt.timedelta(days=dt.date.today().weekday())
    times = _lesson_times(sc)
    # 周课过滤：合并课表 lessons 带 weeks 串才过滤，单周格式原样用
    from .client import expand_weeks
    lessons = [l for l in sc.get("lessons", [])
               if not l.get("weeks") or week in expand_weeks(l["weeks"])]
    rows = _day_rows(lessons, times, monday)
    if a.json:
        _print_json([
            {"date": f"{s:%Y-%m-%d}", "start": f"{s:%H:%M}", "end": f"{e:%H:%M}",
             "name": name, "location": loc, "teacher": tea}
            for _, s, e, name, loc, tea in rows])
        return 0
    if a.grid:
        from .weekgrid import render_week_grid
        print(render_week_grid(rows, week=week, monday=monday,
                               today=dt.date.today(), color=_c,
                               width=None, header_rule=True))
        return 0
    print(_c(f"第 {week} 教学周", "bold"),
          _c(f"{monday:%m/%d} – {monday + dt.timedelta(days=6):%m/%d}", "cyan"))
    if not rows:
        print(_c("这一周没有课", "green"))
        return 0
    last_dow = 0
    for dow, s, e, name, loc, tea in rows:
        if dow != last_dow:
            day = monday + dt.timedelta(days=dow - 1)
            wd = "一二三四五六日"[dow - 1]
            line = _c(f"周{wd} {day:%m/%d}", "yellow")
            if day == dt.date.today():
                line += _c(" ·今天", "cyan")
            print(line)
            last_dow = dow
        print(f"  {s:%H:%M}-{e:%H:%M}  {_pad(_clip(name, 24), 24)}"
              f"{_pad(_clip(loc, 14), 14)}{tea}")
    return 0


def cmd_hw(a) -> int:
    from .homework_scan import ScanPaused
    if a.course is not None and not a.course.strip():
        # 空串若静默放行=意图收窄却被扩成全学期逐课扫描；先于登录探测
        _stderr("--course 关键词不能为空")
        return 1
    days = getattr(a, "days", 90)
    if days < 1:
        _stderr("--days 至少为 1")
        return 1
    cli = _client()
    _login_or_die(cli)
    scope = None if a.all_courses else term.load(cli) or _active_names(_term_schedule(cli))
    if a.course and isinstance(scope, set):
        # --course 下推到 only_courses：只扫匹配的课，别为看一门课付全学期
        # 的逐课作业请求
        kw = a.course.casefold()
        matched = {n for n in scope if kw in n.casefold()}
        if not matched:
            _stderr(f"本学期课表里没有包含「{a.course}」的课"
                    f"（--all-courses 可看全部课）")
            return 1
        scope = matched
    failed: list[str] = []
    paused = None
    try:
        rows = cli.fetch_deadline_overview(
            course=a.course if isinstance(scope, term.ManualTerm) else None,
            horizon_days=days, only_courses=scope, errors=failed,
            refresh=a.refresh, resume=a.resume)
    except ScanPaused as exc:
        paused, rows = str(exc), exc.rows
        _stderr(paused)
    if failed:
        # 拉取失败的课静默跳过=假阴性（用户以为没作业实则拉不到）——必须亮出来
        _stderr("⚠ 这些课的作业没拉到（可能未开放作业功能）："
                + "、".join(_clip(n, 18) for n in failed[:6])
                + (f" 等 {len(failed)} 门" if len(failed) > 6 else ""))
    if a.course:
        kw = a.course.casefold()
        rows = [r for r in rows if kw in str(r["course"]).casefold()]
    if a.json:
        items = [
            {"course": r["course"], "title": r["title"], "status": r["status"],
             "deadline": _jdt(r.get("deadline_dt")) or r.get("deadline"),
             "url": r.get("url") or ""}
            for r in rows]
        _print_json({"stopped": paused, "complete": False, "items": items} if paused else items)
        return 3 if paused else 0
    if not rows:
        if paused or failed:
            return 3 if paused else 1
        what = f"「{a.course}」" if a.course else ""
        print(_c(f"没有待交的作业 {what}✓", "green"))
        return 0
    now = dt.datetime.now()
    widths = [16, 12, 22, 40]
    print(_row(["截止", "剩余", "课程", "作业"], widths))
    for r in rows:
        d = r.get("deadline_dt")
        if d is None:
            dl, left = "未知", _c("—", "gray")
        else:
            dl = f"{d:%m-%d %H:%M}"
            delta = (d - now).total_seconds()
            if delta < 0:
                left = _c("已过期", "red")
            elif delta < 86400:
                left = _c(f"{int(delta // 3600)} 小时", "red")
            elif delta < 3 * 86400:
                left = _c(f"{int(delta // 86400)} 天", "yellow")
            else:
                left = f"{int(delta // 86400)} 天"
        print(_row([dl, left, _clip(r["course"], 22), _clip(r["title"], 40)], widths))
    return 3 if paused else 0


def _hw_status_style(status: str) -> tuple[str, str]:
    """作业状态 → (显示文本, 颜色)：空=未知(灰)；已交(已完成/待批阅)=绿；
    未交=黄；已截止(未交)=红。"""
    from .client import is_homework_pending
    s = (status or "").strip()
    if not s:
        return "未知", "gray"
    if not is_homework_pending(s):
        return s, "green"
    return (s, "red") if "已截止" in s else (s, "yellow")


def _hw_ls_lines(data: dict) -> list[str]:
    """作业列表数据 → 表格行（表头 + 每份一行：序号/作业/状态）。纯渲染零网络。"""
    widths = [4, 36, 12]
    lines = [_row(["序号", "作业", "状态"], widths)]
    for it in data.get("items") or []:
        st, color = _hw_status_style(it.get("status"))
        lines.append(_pad(str(it.get("index") or "?"), widths[0])
                     + "  " + _pad(_clip(it.get("title") or "?", widths[1]),
                                   widths[1])
                     + "  " + _c(_pad(st, widths[2]).rstrip(), color))
    return lines


def _find_course(cli, kw: str, clazzid: str = "") -> dict | None:
    """按关键词找课；--clazzid 给了就按班号精确定位（同名多班选班用）。"""
    return cli.find_course(kw, clazzid)


def _require_course(course: str, clazzid: str = "") -> bool:
    """纯参数校验：课程关键词与 --clazzid 不能同时为空，错参数不付网络请求。"""
    if not (course or "").strip() and not (clazzid or "").strip():
        _stderr("请提供课程名关键词（或指定 --clazzid）")
        return False
    return True


def cmd_hw_grades(a) -> int:
    """查看单门课已公布的作业分数与本页得分率。"""
    from .grades import GradeError, GradePaused, overview
    if not _require_course(a.course, a.clazzid):
        return 1
    if a.offset < 0 or not 1 <= a.limit <= 30:
        _stderr("offset 必须非负，limit 须为 1 到 30")
        return 1
    cli = _client()
    _login_or_die(cli)
    try:
        result = overview(cli, a.course, a.clazzid, a.offset, a.limit)
    except GradeError as exc:
        _stderr(str(exc))
        return 3 if (isinstance(exc, GradePaused) or "9010" in str(exc)) else 1
    except Exception as exc:
        _stderr("读取作业成绩失败，请核对网络和登录状态。")
        return 3 if "9010" in str(exc) else 1
    if a.json:
        _print_json(result)
    else:
        print(result["course"], result["note"])
        for row in result["items"]:
            score = "—" if row["score"] is None else f"{row['score']:g}"
            full = "—" if row["fullScore"] is None else f"{row['fullScore']:g}"
            rate = row.get("reason") or f"{row['ratePercent']:.2f}%"
            print(f"{row['index']}. {row['title']}  {score}/{full}  {rate}")
        info = result["pageSummary"]
        if info["counted"]:
            print(f"本页计入 {info['counted']} 份，合计 {info['score']:g}/{info['fullScore']:g}，"
                  f"得分率 {info['ratePercent']:.2f}%")
        else:
            print("本页没有可计入的作业成绩。")
        if result["stopped"]:
            _stderr(result["stopped"])
        if result["nextOffset"] is not None:
            print(f"下一页请加 --offset {result['nextOffset']}")
    return 3 if result["stopped"] else 0


def cmd_hw_ls(a) -> int:
    if not _require_course(a.course, a.clazzid):
        return 1
    cli = _client()
    _login_or_die(cli)
    c = _find_course(cli, a.course, a.clazzid)
    if not c:
        hint = f"（--clazzid {a.clazzid} 也不匹配）" if a.clazzid else ""
        _stderr(f"未找到包含「{a.course}」的课程{hint}")
        return 1
    try:
        data = cli.fetch_homework(c)
    except RuntimeError as e:
        if "workEnc" in str(e) and a.clazzid:
            # 用户已选班仍失败：别再建议"加 --clazzid"，直接给出同名其他班号
            others = [str(x["clazzid"]) for x in cli.fetch_courses()
                      if x["name"] == c["name"]
                      and str(x["clazzid"]) != a.clazzid]
            hint = (f"；同名班还有：{'、'.join(others)}"
                    if others else "")
            _stderr(f"班 {a.clazzid} 未生成作业签名（可能未开放作业功能）{hint}")
            return 1
        raise
    items = data.get("items") or []
    if a.json:
        prog = data.get("progress")
        _print_json({
            "course": c["name"],
            "progress": {"done": prog[0], "total": prog[1]} if prog else None,
            "items": [{"index": it["index"], "title": it["title"],
                       "status": it["status"] or "", "url": it["url"] or ""}
                      for it in items]})
        return 0
    head = f"作业 {len(items)} 份"
    if data.get("progress"):
        head += f"（进度 {data['progress'][0]}/{data['progress'][1]}）"
    print(_c(c["name"], "bold"), _c(head, "cyan"))
    if not items:
        print(_c("（没有作业）", "dim"))
        return 0
    for line in _hw_ls_lines(data):
        print(line)
    print(_c("\n详情：xxt hw-info 课程名 序号", "dim"))
    return 0


def _hw_info_lines(d: dict) -> list[str]:
    """作业详情 dict → 键值展示行（缺字段 → "—"；时间单边不拼"至"）。纯渲染零网络。"""
    def v(key):
        s = d.get(key)
        return str(s) if s not in (None, "") else "—"
    st, color = _hw_status_style(d.get("status"))
    start, end = d.get("start_time"), d.get("deadline")
    span = f"{start} 至 {end}" if start and end else (start or end or "—")
    rows = [
        ("作业", _clip(v("title"), 56)),
        ("状态", _c(st, color)),
        ("题量", v("question_count")),
        ("满分", v("full_score")),
        ("作答时间", span),
        ("得分", v("score")),
    ]
    return [_row([k, val], [10, 44]) for k, val in rows]


def cmd_hw_questions(a) -> int:
    """预览可见题目，仅在指定目录时下载题图。"""
    if a.index < 1:
        _stderr("序号从 1 开始")
        return 1
    if not _require_course(a.course, a.clazzid):
        return 1
    from .client import _open_download
    from .questions import PreviewError, preview

    cli = _client()
    _login_or_die(cli)
    try:
        result, images = preview(cli, a.course, a.index, a.title, bool(a.images), a.clazzid,
                                 attachment_ref=a.attachment, save_dir=a.save_dir)
    except PreviewError as exc:
        _stderr(str(exc))
        return 1
    except Exception:
        _stderr("读取作业预览失败，请检查网络或登录状态。")
        return 1
    result["files"] = []
    if images:
        Path(a.images).mkdir(parents=True, exist_ok=True)
        for i, (fmt, data) in enumerate(images, 1):
            with _open_download(a.images, f"question-{i}.{fmt}") as out:
                out.write(data)
                result["files"].append(out.name)
    if a.json:
        _print_json(result)
    else:
        print(result["title"], result["status"])
        for q in result["items"]:
            print(f"{q['number']}. {q['stem']}")
            for option in q["options"]:
                print("  ", option)
        for i, path in enumerate(result["files"], 1):
            print(f"[图{i}] {path}")
        for item in result["attachments"]:
            print(f"[第{item['question']}题附件] {item['name']}  {item.get('ref') or item['reason']}")
        if "download" in result:
            print("已保存", result["download"]["path"])
        for key in ("warning", "stopped"):
            if key in result:
                _stderr(result[key])
    return 1 if "stopped" in result else 0


def cmd_hw_info(a) -> int:
    if a.index < 1:   # 纯参数校验先于登录探测，错参数不付网络请求
        _stderr("序号从 1 开始")
        return 1
    if not _require_course(a.course, a.clazzid):
        return 1
    cli = _client()
    _login_or_die(cli)
    c = _find_course(cli, a.course, a.clazzid)
    if not c:
        hint = f"（--clazzid {a.clazzid} 也不匹配）" if a.clazzid else ""
        _stderr(f"未找到包含「{a.course}」的课程{hint}")
        return 1
    try:
        d = cli.fetch_homework_detail(c, a.index)
    except IndexError as e:
        _stderr(str(e))
        return 1
    if a.json:
        _print_json({
            "course": c["name"], "index": d["index"], "status": d["status"],
            "title": d.get("title"), "questionCount": d.get("question_count"),
            "fullScore": d.get("full_score"), "startTime": d.get("start_time"),
            "deadline": d.get("deadline"), "score": d.get("score")})
        return 0
    print(_c(c["name"], "bold"), _c(f"第 {d['index']} 份作业", "cyan"))
    for line in _hw_info_lines(d):
        print(line)
    return 0


def cmd_exam(a) -> int:
    cli = _client()
    _login_or_die(cli)
    from .client import parse_exam_rows
    rows = parse_exam_rows(cli.fetch_exams())
    sc = _cached_schedule()
    start = _term_start(sc) if sc else None
    if start and not a.all:
        rows = [r for r in rows if r["start"].date() >= start]
    course_kw = (getattr(a, "course", "") or "").strip()
    if course_kw:
        kw = course_kw.casefold()
        rows = [r for r in rows if kw in r["name"].casefold()]
    if a.json:
        _print_json([
            {"name": r["name"], "start": _jdt(r["start"]), "end": _jdt(r["end"]),
             "durationMin": r["durationMin"], "status": r["status"],
             "answer": r["answer"], "score": r["score"], "mode": r["mode"]}
            for r in rows])
        return 0
    if start and not a.all:
        print(_c(f"（只显示 {start:%Y-%m-%d} 开学后的考试；--all 看全部）",
                 "dim"))
    elif not start and not a.all:
        # 无课表缓存 → 学期过滤静默失效，明说（跑一次 today/week 会建缓存）
        print(_c("（无课表缓存，学期过滤未生效，往年考试也在内；"
                 "先跑一次 xxt today 建缓存）", "dim"))
    if not rows:
        print(_c("没有考试安排", "green"))
        return 0
    widths = [22, 17, 8, 10, 8]
    # --all 混排多个学年，时间列带两位年份才分得清往年今年
    tfmt = "%y-%m-%d %H:%M" if a.all else "%m-%d %H:%M"
    now = dt.datetime.now()
    print(_c(_row(["考试", "时间", "时长", "状态", "分数"], widths), "bold"))
    print(_c("─" * 73, "dim"))
    for r in rows:
        st_raw = _clip(r.get("status") or "?", 10)
        if r["start"] <= now <= r["end"] or "进行中" in st_raw:
            st = _c(st_raw, "bold", "red")
        elif r["start"] > now or "未开始" in st_raw:
            days = (r["start"].date() - now.date()).days
            st = _c(st_raw, "yellow" if days <= 3 else "cyan")
        else:
            st = _c(st_raw, "gray")
        sc_raw = str(r.get("score") or "").strip()
        sc_txt = (_c(f"{sc_raw} 分", "green")
                  if re.fullmatch(r"\d+(?:\.\d+)?", sc_raw) else _c("—", "gray"))
        print(_row([_clip(r["name"], 22), f"{r['start']:{tfmt}}",
                    f"{r['durationMin']}分", st, sc_txt], widths))
    return 0


def _notice_time(it) -> str:
    """sendTime / completeTime 统一归一 → "YYYY-MM-DD HH:MM"。"""
    from .client import notice_time_str
    return notice_time_str(it)


def cmd_notice(a) -> int:
    if a.limit < 1:   # 纯参数校验先于登录探测
        _stderr("--limit 至少为 1")
        return 1
    limit = min(a.limit, 100)
    att_type = (getattr(a, "type", "") or "").strip()
    from .client import parse_notice_attachments, strip_tags
    cli = _client()
    _login_or_die(cli)
    items = cli.fetch_notices(limit=limit, unread_only=a.unread,
                              keyword=a.kw or "", attachment_type=att_type)
    if a.json:
        _print_json([
            {"title": (it.get("title") or "").strip(),
             "sender": it.get("createrName") or it.get("sender") or "",
             "time": _notice_time(it),
             "unread": str(it.get("isread", "1")) == "0",
             "content": strip_tags(it.get("content") or ""),
             "attachments": parse_notice_attachments(it.get("attachment"))}
            for it in items])
        return 0
    if not items:
        what = "未读" if a.unread else ""
        if a.kw:
            what += f"含「{a.kw}」的"
        if att_type:
            what += f"类型 {att_type} "
        print(_c(f"没有{what}通知", "green"))
        return 0
    for it in items:
        unread = str(it.get("isread", "1")) == "0"
        head = _c("●", "cyan") if unread else _c("·", "gray")
        title = (it.get("title") or "").strip()
        sender = it.get("createrName") or it.get("sender") or ""
        atts = parse_notice_attachments(it.get("attachment"))
        att_tag = ""
        if atts:
            kinds = ",".join(dict.fromkeys(x["kind"] for x in atts))
            att_tag = " " + _c(f"[{kinds}]", "yellow")
        print(f"{head} {title}{att_tag}")
        print(_c(f"   {sender} · {_notice_time(it)}", "dim"))
        for att in atts:
            if att.get("title"):
                print(_c(f"   📎 [{att['kind']}] {att['title']}", "dim"))
        if a.full:
            body = strip_tags(it.get("content") or "").strip()
            if body:
                print(f"   {body}")
                print()
    return 0


def cmd_progress(a) -> int:
    cli = _client()
    _login_or_die(cli)
    scope = None if a.all_courses else term.load(cli) or _active_names(_term_schedule(cli))
    rows = cli.fetch_progress_overview(only_courses=scope)
    # 同课两班去重：total 优先（10/10 已完成的班不该压掉 3/20 还差 17 个的班，
    # 旧键序 done 优先会让这门课从待办看板整个消失）
    best: dict[str, dict] = {}
    for r in rows:
        old = best.get(r["course"])
        if old is None or ((r.get("total") or -1), (r.get("done") or -1)) > \
                ((old.get("total") or -1), (old.get("done") or -1)):
            best[r["course"]] = r
    failed = [(n, r) for n, r in best.items() if r.get("done") is None]
    if failed:
        _stderr("⚠ 以下课程进度未拉到："
                + "、".join(_clip(n, 18) for n, _ in failed[:6])
                + (f" 等 {len(failed)} 门" if len(failed) > 6 else ""))
    show_all = bool(getattr(a, "all", False))
    if show_all:
        todo = [(n, r) for n, r in best.items() if r.get("done") is not None]
    else:
        todo = [(n, r) for n, r in best.items()
                if r.get("total") and r["total"] > (r.get("done") or 0)]
    todo.sort(key=lambda x: -((x[1].get("total") or 0) - (x[1].get("done") or 0)))
    if a.json:
        _print_json([
            {"course": name, "done": r.get("done") or 0, "total": r.get("total") or 0,
             "left": max(0, (r.get("total") or 0) - (r.get("done") or 0))}
            for name, r in todo])
        return 0
    if not todo:
        if failed and not any(r.get("done") is not None for r in best.values()):
            print(_c("未能获取任何课程的任务点进度（请检查网络或上方失败列表）", "yellow"))
            return 1
        if failed:
            print(_c("其余课程任务点已完成（部分课程拉取失败，见上方告警）", "yellow"))
            return 0
        print(_c("任务点全部完成 ✓", "green"))
        return 0
    for name, r in todo:
        done, total = r.get("done") or 0, r.get("total") or 0
        left = max(0, total - done)
        bar = _progress_bar(done, max(1, total), width=14, fill_style="green")
        tail = (_c("已完成 ✓", "green") if left == 0
                else _c(f"差 {left} 个", "yellow" if left < 5 else "red"))
        print(f"{_pad(_clip(name, 28), 30)} {bar} {_pad(f'{done}/{total}', 7, right=False)} {tail}")
    return 0


def cmd_materials(a) -> int:
    if not _require_course(a.course, getattr(a, "clazzid", "")):
        return 1
    if a.depth < 1:
        _stderr("--depth 至少为 1")
        return 1
    cli = _client()
    _login_or_die(cli)
    c = _find_course(cli, a.course, getattr(a, "clazzid", ""))
    if not c:
        hint = f"（--clazzid {a.clazzid} 也不匹配）" if getattr(a, "clazzid", "") else ""
        _stderr(f"未找到包含「{a.course}」的课程{hint}")
        return 1
    folder = getattr(a, "folder", 0) or 0
    enc = getattr(a, "enc", "") or ""
    if a.find:
        items = cli.fetch_materials_recursive(c, a.find, max_depth=a.depth)
    else:
        items = cli.fetch_materials(c, folder_data_id=folder, folder_enc=enc)
    if a.json:
        _print_json(items)
        return 0
    if not items:
        print(_c("（空）", "dim"))
        return 0
    for it in items:
        kind = it.get("type", "")
        idtag = _c(f"[{it.get('data_id')}]", "dim")
        icon = _c("📁", "cyan") if kind == "afolder" else "📄"
        label = it.get("path") or it.get("name") or "?"
        enc_hint = f"  enc={it['enc']}" if kind == "afolder" and it.get("enc") else ""
        print(f"{icon} {label}  {idtag}{_c(enc_hint, 'dim')}")
    print(_c("\n下载：xxt download 课程名 --id 编号（或 --find 关键词）",
             "dim"))
    return 0


def cmd_chapters(a) -> int:
    """章节任务点明细——"这门课到底还剩哪几个视频没刷"。"""
    if not _require_course(a.course, getattr(a, "clazzid", "")):
        return 1
    cli = _client()
    _login_or_die(cli)
    c = _find_course(cli, a.course, getattr(a, "clazzid", ""))
    if not c:
        hint = f"（--clazzid {a.clazzid} 也不匹配）" if getattr(a, "clazzid", "") else ""
        _stderr(f"未找到包含「{a.course}」的课程{hint}")
        return 1
    data = cli.fetch_chapters(c)
    prog = data.get("progress")
    nodes = data.get("nodes") or []
    if a.json:
        _print_json({
            "course": c["name"],
            "progress": ({"done": prog[0], "total": prog[1]}
                         if prog else None),
            "nodes": [{"level": lvl, "text": t} for lvl, t in nodes],
        })
        return 0
    print(_c(c["name"], "bold"),
          _c(f"任务点 {prog[0]}/{prog[1]}" if prog else "（无总进度）", "cyan"))
    if prog:
        bar = _progress_bar(prog[0], prog[1], width=16, fill_style="green")
        left = prog[1] - prog[0]
        tail = _c(f" 差 {left} 个", "red") if left else _c(" 全部完成 ✓", "green")
        print(f"{bar}{tail}")
    # --todo 只看没完成的：跳过"已完成"小节；一级章没小节待办时也不必出
    todo_only = a.todo
    shown = 0
    for lvl, text in nodes:
        pending = "待完成" in text
        if todo_only:
            if lvl == 0:
                continue          # 汇总行不含状态，todo 模式只出待办小节
            if not pending:
                continue
        if lvl == 0:
            print(_c(text, "bold", "cyan"))
        elif pending:
            print(_c(text, "red"))
        elif "已完成" in text:
            if not todo_only:
                print(_c(text, "dim"))
        else:
            if not todo_only:
                print(text)
        shown += 1
    if not shown:
        done_all = bool(prog) and prog[0] >= prog[1]
        print(_c("没有待完成的任务点 ✓" if done_all else "（没有章节内容）",
                 "green" if done_all else "dim"))
    elif todo_only:
        n_left = sum(1 for lvl, t in nodes if lvl == 1 and "待完成" in t)
        print(_c(f"\n共 {n_left} 个小节有待完成任务点", "dim"))
    return 0


def _try_download(cli, c: dict, data_id: int, save: str, name: str,
                  code: str = ""):
    """下载；9010 反爬拦截时按需引导人工验证码（不自动识码）。

    拦截未解除一律 raise RuntimeError("9010 …")——main 会映射成退出码 3，
    README 的退出码契约才兑现（return None 只能落 1）。
    """
    try:
        return cli.download_material(c, data_id, save, name)
    except RuntimeError as e:
        if "9010" not in str(e):
            raise
    # 反爬拦截：验证码必须人工识读（程序不自动 OCR，那是反爬要防的滥用）
    cap = str(Path.home() / ".xxt_captcha.png")
    if code:
        # --code 是针对上一次存的图提交（取图会换新图作废旧码，别再取）
        pass
    else:
        if not cli.fetch_antispider_captcha(cap):
            raise RuntimeError(f"9010 反爬拦截，且取验证码图片失败，稍后再试")
        try:
            if sys.stdin.isatty():
                print(_c(f"触发学习通反爬拦截，验证码已存 {cap}（打开看图）",
                         "yellow"))
                for _ in range(3):
                    code = input("输入图中 4 位验证码（回车放弃）: ").strip()
                    if not code:
                        break
                    if len(code) == 4:
                        break
        except EOFError:
            code = ""
        if len(code) != 4:
            raise RuntimeError(
                f"9010 反爬拦截未解除。验证码图片已存：{cap}\n"
                f"打开图片识读后重跑，加 --code 四位码 参数提交")
    if not cli.submit_antispider_captcha(code):
        cli.fetch_antispider_captcha(cap)   # 换一张新图供下次尝试
        raise RuntimeError(
            "9010 验证码不对或已跨会话失效（验证码与取图会话绑定）。"
            f"最稳路径：在本机终端直接跑 xxt download（交互输入验证码）。"
            f"已换新图：{cap}")
    return cli.download_material(c, data_id, save, name)


def cmd_download(a) -> int:
    if not _require_course(a.course, getattr(a, "clazzid", "")):
        return 1
    if not a.id and not a.find:
        _stderr("要 --id 编号或 --find 关键词（先 xxt materials 看看）")
        return 1
    cli = _client()
    _login_or_die(cli)
    c = _find_course(cli, a.course, getattr(a, "clazzid", ""))
    if not c:
        hint = f"（--clazzid {a.clazzid} 也不匹配）" if getattr(a, "clazzid", "") else ""
        _stderr(f"未找到包含「{a.course}」的课程{hint}")
        return 1
    hit = None
    # --id 时先查顶层（1 个请求就够），没有再递归下钻——一律 DFS 会为
    # 顶层文件白付整棵资料树的请求，还受 50 条命中封顶牵连
    if a.id:
        for it in cli.fetch_materials(c):
            if it.get("data_id") == a.id:
                if it.get("type") == "afolder":
                    _stderr(f"编号 {a.id} 是文件夹，无法直接下载")
                    return 1
                hit = it
                break
    if hit is None:
        items = cli.fetch_materials_recursive(c, a.find or "", max_depth=4)
        kw = (a.find or "").casefold()
        for it in items:
            if a.id and it.get("data_id") == a.id:
                if it.get("type") == "afolder":
                    _stderr(f"编号 {a.id} 是文件夹，无法直接下载")
                    return 1
                hit = it
                break
            if not a.id and kw:
                if it.get("type") == "afolder":
                    continue
                target_name = str(it.get("path") or it.get("name") or "")
                if kw in target_name.casefold():
                    hit = it
                    break
    if not hit:
        _stderr("没找到匹配的文件（先 xxt materials 看看）")
        return 1
    save = str(Path(a.dir).resolve())
    out_name = (getattr(a, "name", "") or "").strip() or hit["name"]
    out = _try_download(cli, c, hit["data_id"], save, out_name, a.code)
    if not out:
        return 1
    print(_c(f"已下载：{out['path']}（{out['size'] // 1024} KB）", "green"))
    return 0


def cmd_active(a) -> int:
    """课程课堂活动列表（签到/随堂测验/投票/抢答等）。"""
    if not _require_course(a.course, a.clazzid):
        return 1
    cli = _client()
    _login_or_die(cli)
    c = _find_course(cli, a.course, a.clazzid)
    if not c:
        hint = f"（--clazzid {a.clazzid} 也不匹配）" if a.clazzid else ""
        _stderr(f"未找到包含「{a.course}」的课程{hint}")
        return 1
    items = cli.fetch_activities(c)
    if a.ongoing:
        items = [it for it in items if it["status_code"] == 1]
    if a.json:
        _print_json({"course": c["name"], "clazzid": c["clazzid"], "items": items})
        return 0
    print(_c(c["name"], "bold"), _c(f"课堂活动 {len(items)} 项", "cyan"))
    if not items:
        print(_c("（没有进行中的活动）" if a.ongoing else "（暂无课堂活动记录）", "dim"))
        return 0
    widths = [12, 26, 8, 8, 16]
    print(_c(_row(["类型", "名称", "状态", "参与", "时间"], widths), "dim"))
    print(_c("─" * 78, "dim"))
    for it in items:
        st = (_c("进行中", "bold", "red") if it["status_code"] == 1
              else _c(it["status"], "gray"))
        part = _c("已参与", "green") if it["participated"] else _c("未参与", "yellow")
        print(_row([_clip(it["type_name"], 12), _clip(it["title"], 26),
                    st, part, _clip(it["time"] or "—", 16)], widths))
    return 0


def cmd_course_notice(a) -> int:
    """课程公告/课程详情弹窗内容。"""
    if not _require_course(a.course, a.clazzid):
        return 1
    cli = _client()
    _login_or_die(cli)
    c = _find_course(cli, a.course, a.clazzid)
    if not c:
        hint = f"（--clazzid {a.clazzid} 也不匹配）" if a.clazzid else ""
        _stderr(f"未找到包含「{a.course}」的课程{hint}")
        return 1
    items = cli.fetch_course_notices(c)
    if a.json:
        _print_json({"course": c["name"], "clazzid": c["clazzid"], "items": items})
        return 0
    print(_c(c["name"], "bold"), _c(f"课程公告/信息（{len(items)} 项）", "cyan"))
    if not items:
        print(_c("（暂无课程公告）", "dim"))
        return 0
    for it in items:
        print(_c(f"■ {it['label']}", "yellow"))
        print(f"  {it['content']}")
    return 0


def cmd_wrong(a) -> int:
    """课程错题集查询。"""
    if not _require_course(a.course, a.clazzid):
        return 1
    cli = _client()
    _login_or_die(cli)
    c = _find_course(cli, a.course, a.clazzid)
    if not c:
        hint = f"（--clazzid {a.clazzid} 也不匹配）" if a.clazzid else ""
        _stderr(f"未找到包含「{a.course}」的课程{hint}")
        return 1
    items = cli.fetch_wrong_questions(c, keyword=a.kw or "", qtype=a.type or "")
    if a.json:
        _print_json({"course": c["name"], "clazzid": c["clazzid"], "items": items})
        return 0
    print(_c(c["name"], "bold"), _c(f"错题集（{len(items)} 题）", "cyan"))
    if not items:
        print(_c("（暂无错题）", "green"))
        return 0
    for q in items:
        tag = f"[{q['type']}] " if q.get("type") else ""
        print(f"{q['index']}. {tag}{q['stem']}")
        for opt in q.get("options") or []:
            print(f"   {opt}")
        if q.get("answer"):
            print(_c(f"   参考：{q['answer']}", "dim"))
    return 0


def cmd_pan_dl(a) -> int:
    """下载个人云盘单个文件（<500MB）。"""
    if not (a.file_id or "").strip():
        _stderr("请提供云盘文件 id（先运行 xxt pan 查看）")
        return 1
    cli = _client()
    _login_or_die(cli)
    save = str(Path(a.dir).resolve())
    out = cli.download_pan_file(a.file_id, save, folder_id=a.folder or "", filename=a.name or "")
    if a.json:
        _print_json(out)
        return 0
    print(_c(f"已下载：{out['path']}（{out['size'] // 1024} KB）", "green"))
    return 0


def cmd_digest(a) -> int:
    """每日简报：今日课表 + 下一节课 + 近期截止作业 + 最新通知（--offline 零网络）。"""
    from .homework_scan import ScanPaused
    if a.days < 1 or a.notices < 0:
        _stderr("--days 至少为 1，--notices 不能为负")
        return 1
    now = dt.datetime.now()
    today = now.date()
    sc = _cached_schedule()
    cli = None
    manual = None
    if not a.offline:
        cli = _client()
        _login_or_die(cli)
        manual = term.load(cli)
        if sc is None and not manual:
            sc = _term_schedule(cli)
    week = _current_week(sc, today) if sc else 0
    today_rows = _today_rows(sc) if sc else []
    nxt = _next_lesson(sc, now) if sc else None

    hw_rows: list[dict] = []
    hw_failed: list[str] = []
    notices: list[dict] = []
    if not a.offline:
        names = manual or _active_names(sc or {})
        try:
            hw_rows = cli.fetch_deadline_overview(
                horizon_days=a.days, only_courses=names, errors=hw_failed)
        except ScanPaused as exc:
            _stderr(str(exc))
            if a.json:
                _print_json({"stopped": str(exc), "complete": False})
            return 3
        except Exception as e:
            _stderr(f"⚠ 作业截止拉取失败：{e}")
            if manual:
                return 1
        if a.notices > 0:
            try:
                notices = cli.fetch_notices(limit=min(a.notices, 50))
            except Exception as e:
                _stderr(f"⚠ 通知拉取失败：{e}")

    if a.json:
        from .client import parse_notice_attachments, strip_tags
        _print_json({
            "date": f"{today:%Y-%m-%d}",
            "week": week,
            "offline": bool(a.offline),
            "today": [
                {"start": _jdt(s), "end": _jdt(e), "name": name,
                 "location": loc, "teacher": tea,
                 "state": "进行中" if s <= now <= e else ("已结束" if e < now else "未开始")}
                for _, s, e, name, loc, tea in today_rows],
            "next": (None if not nxt else {
                "name": nxt[3], "start": _jdt(nxt[1]), "end": _jdt(nxt[2]),
                "location": nxt[4], "teacher": nxt[5], "daysAhead": nxt[0],
                "minutesLeft": int((nxt[1] - now).total_seconds() // 60)}),
            "deadlines": [
                {"course": r["course"], "title": r["title"], "status": r["status"],
                 "deadline": _jdt(r.get("deadline_dt")) or r.get("deadline")}
                for r in hw_rows],
            "deadline_errors": hw_failed,
            "notices": [
                {"title": (it.get("title") or "").strip(),
                 "sender": it.get("createrName") or "",
                 "time": _notice_time(it),
                 "unread": str(it.get("isread", "1")) == "0",
                 "summary": strip_tags(it.get("content") or "")[:120],
                 "attachments": parse_notice_attachments(it.get("attachment"))}
                for it in notices],
        })
        return 0

    wd = "一二三四五六日"[today.weekday()]
    mode_tag = " · 离线模式" if a.offline else ""
    print(_c(f"学习通今日简报 · {today:%Y-%m-%d} 周{wd}", "bold"),
          _c((f"第 {week} 周" if week else "无课表缓存") + mode_tag, "cyan"))

    print(_c("\n[今日课表]", "bold"))
    if not sc:
        print(_c("  无本地课表缓存（运行 xxt refresh 同步）", "dim"))
    elif not today_rows:
        print(_c("  今天没有课 ✓", "green"))
    else:
        for _, s, e, name, loc, tea in today_rows:
            st = (_c("进行中", "green") if s <= now <= e
                  else (_c("已结束", "gray") if e < now else _c("未开始", "dim")))
            print(f"  {s:%H:%M}-{e:%H:%M}  {_clip(name, 26)}  {_clip(loc, 14)}  {st}")

    if nxt:
        off, s, e, name, loc, tea = nxt
        when = "今天" if off == 0 else ("明天" if off == 1 else f"{off} 天后")
        mins = int((s - now).total_seconds() // 60)
        print(_c("\n[下一节课]", "bold"),
              f"{name} {s:%H:%M}-{e:%H:%M}（{when} · 还有 {_fmt_countdown(mins)}）")

    if not a.offline:
        print(_c(f"\n[待交作业（含已过期，未来 {a.days} 天窗）]", "bold"))
        if hw_failed:
            _stderr("⚠ 未拉到作业：" + "、".join(_clip(n, 18) for n in hw_failed[:6]))
        if not hw_rows and not hw_failed:
            print(_c("  没有待交作业 ✓", "green"))
        else:
            for r in hw_rows[:10]:
                d = r.get("deadline_dt")
                dl = f"{d:%m-%d %H:%M}" if d else (r.get("deadline") or "截止未知")
                print(f"  {dl:<14} {_clip(r['course'], 18)} · {_clip(r['title'], 32)}")
            if len(hw_rows) > 10:
                print(_c(f"  … 其余 {len(hw_rows) - 10} 项略（完整列表见 xxt hw）", "dim"))

        if a.notices > 0:
            print(_c(f"\n[最新通知（{len(notices)} 条）]", "bold"))
            if not notices:
                print(_c("  暂无通知", "dim"))
            for it in notices:
                mark = _c("●", "cyan") if str(it.get("isread", "1")) == "0" else _c("·", "gray")
                print(f"  {mark} {_clip((it.get('title') or '').strip(), 42)}  "
                      + _c(f"{_notice_time(it)}", "dim"))
    return 0


def cmd_pan(a) -> int:
    cli = _client()
    _login_or_die(cli)
    d = cli.fetch_pan_files(a.folder)
    if a.json:
        _print_json(d)
        return 0
    rows = d.get("items") if isinstance(d, dict) else d
    where = d.get("where", "?") if isinstance(d, dict) else "?"
    print(_c(f"{where}（{len(rows or [])} 项）", "dim"))
    for f in rows or []:
        kind = f.get("kind") or f.get("type") or ""
        size = f"  {_pad(f.get('size') or '-', 8)}" if kind != "folder" else ""
        print(f"{'📁' if kind == 'folder' else '📄'} "
              f"{f.get('name') or f.get('title')}{size}  "
              + _c(f"[{f.get('id', '')}]", "dim"))
    if any((f.get("kind") == "folder" for f in rows or [])):
        print(_c("下钻：xxt pan 文件夹id", "dim"))
    return 0


def cmd_ics(a) -> int:
    # 直接用 client.build_ics + 课表缓存：import server 会连带 FastMCP
    # （CLI 零依赖承诺），且缓存命中时省 20+ 请求（含登录探测）
    from .client import build_ics
    sc = _cached_schedule()
    if sc is None:
        cli = _client()
        _login_or_die(cli)
        sc = _term_schedule(cli)
    ics = build_ics(sc.get("lessons", []), sc.get("curriculum", {}),
                    cal_name=f"课表-{sc.get('curriculum', {}).get('schoolYear', '')}")
    path = Path(a.output).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(ics, encoding="utf-8", newline="")
    print(_c(f"已导出：{path}（{ics.count('BEGIN:VEVENT')} 节课，"
             f"含 30 分钟前提醒）", "green"))
    return 0


# ---------------------------------------------------------------- 装配

def _cli_version() -> str:
    try:
        from importlib.metadata import version
        return version("xuexitong-cli")
    except Exception:
        from . import __version__
        return __version__


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="xxt", description="学习通命令行",
        epilog=(
            "常用流示例:\n"
            "  xxt today / xxt next                  看今天课表与下一节倒计时\n"
            "  xxt week --grid                       终端一周课表网格（自适应终端宽度）\n"
            "  xxt hw --course 数字信号               查单门课待交作业截止\n"
            "  xxt materials 数图 --find 实验         递归搜索资料并拿编号\n"
            "  xxt download 数图 --find 实验 --dir .  下载第一个匹配文件\n"
            "  xxt status --probe                    检查本机数据目录、缓存与登录态\n\n"
            "退出码:\n"
            "  0 成功  |  1 一般错误/参数非法  |  2 未登录或命令行用法错  |  3 触发 9010 反爬  |  130 Ctrl+C\n\n"
            "环境变量:\n"
            "  XXT_HOME                             指定 config.json/store.json 数据目录\n"
            "  CHAOXING_PHONE / CHAOXING_PASSWORD   免落盘登录凭据（优先级高于 config.json）\n"
            "  NO_COLOR / FORCE_COLOR / XXT_TABLE=1 控制终端配色与管道表格输出"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--version", action="version",
                   version=f"xuexitong-cli {_cli_version()}")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("login", help="显式登录并保存会话 cookie")
    s.add_argument("--phone", default="", help="手机号（缺省读环境变量/config.json）")
    s.add_argument("--password", default="", help="密码（缺省读环境变量/config.json）")
    s.add_argument("--json", action="store_true", help="输出 JSON（脚本/agent 友好）")
    s.set_defaults(fn=cmd_login)

    s = sub.add_parser("refresh", help="强制刷新全学期课表缓存（store.json）")
    s.add_argument("--json", action="store_true", help="输出 JSON（脚本/agent 友好）")
    s.set_defaults(fn=cmd_refresh)

    s = sub.add_parser("digest", help="今日简报（课表 + 下节课 + 近期截止 + 最新通知）")
    s.add_argument("--offline", action="store_true", help="纯离线模式（只读本地课表缓存，零网络）")
    s.add_argument("--days", type=int, default=7, help="截止作业窗口天数（默认 7）")
    s.add_argument("--notices", type=int, default=5, help="展示最新通知条数（默认 5，0 为跳过）")
    s.add_argument("--json", action="store_true", help="输出 JSON（脚本/agent 友好）")
    s.set_defaults(fn=cmd_digest)

    s = sub.add_parser("whoami", help="我是谁（姓名/学校/uid）")
    s.add_argument("--json", action="store_true", help="输出 JSON（脚本/agent 友好）")
    s.set_defaults(fn=cmd_whoami)

    s = sub.add_parser("status", help="本机状态（缓存/登录凭据，默认零网络）")
    s.add_argument("--probe", action="store_true",
                   help="真探测一次登录态（1~2 个请求）")
    s.add_argument("--json", action="store_true", help="输出 JSON（脚本/agent 友好）")
    s.set_defaults(fn=cmd_status)

    s = sub.add_parser("courses", help="课程列表（★=本学期）")
    s.add_argument("--json", action="store_true", help="输出 JSON（脚本/agent 友好）")
    s.set_defaults(fn=cmd_courses)

    s = sub.add_parser("term", help="手选本学期课程（无课表也可用）")
    actions = s.add_subparsers(dest="action", required=True)
    for action, help_text in (("list", "查看课程序号和手选名单"), ("set", "替换手选名单"),
                              ("clear", "清空手选名单并恢复默认筛选")):
        cmd = actions.add_parser(action, help=help_text)
        if action == "set":
            cmd.add_argument("indices", nargs="+", type=int, help="term list 里的序号")
        cmd.add_argument("--json", action="store_true", help="输出 JSON")
        cmd.set_defaults(fn=cmd_term)

    s = sub.add_parser("today", help="今天的课")
    s.add_argument("--json", action="store_true", help="输出 JSON（脚本/agent 友好）")
    s.set_defaults(fn=cmd_today)

    s = sub.add_parser("next", help="下一节课（含倒计时，最多看 14 天）")
    s.add_argument("--json", action="store_true", help="输出 JSON（脚本/agent 友好）")
    s.set_defaults(fn=cmd_next)

    s = sub.add_parser("week", help="整周课表")
    s.add_argument("week", nargs="?", type=int, help="周数（缺省本周）")
    s.add_argument("--grid", action="store_true", help="终端课表网格图")
    s.add_argument("--json", action="store_true", help="输出 JSON（脚本/agent 友好）")
    s.set_defaults(fn=cmd_week)

    s = sub.add_parser("hw", help="待交作业截止看板（本学期）")
    s.add_argument("--all-courses", action="store_true",
                   help="不过滤往年课（默认只看本学期）")
    s.add_argument("--course", default=None,
                   help="只看课名包含关键词的作业")
    s.add_argument("--days", type=int, default=90,
                   help="只看未来 N 天内截止的作业（默认 90）")
    policy = s.add_mutually_exclusive_group()
    policy.add_argument("--refresh", action="store_true", help="本次刷新作业列表和截止详情，不解除暂停")
    policy.add_argument("--resume", action="store_true", help="本人确认验证或限流解除后继续上次查询")
    s.add_argument("--json", action="store_true", help="输出 JSON（脚本/agent 友好）")
    s.set_defaults(fn=cmd_hw)

    s = sub.add_parser("hw-grades", help="单门课已公布的作业成绩和本页得分率")
    s.add_argument("course", help="课名关键词")
    s.add_argument("--clazzid", default="", help="同名课程的班号")
    s.add_argument("--offset", type=int, default=0, help="跳过的候选作业数")
    s.add_argument("--limit", type=int, default=20, help="本页最多查看份数（1 到 30）")
    s.add_argument("--json", action="store_true", help="输出 JSON")
    s.set_defaults(fn=cmd_hw_grades)

    s = sub.add_parser("hw-ls", help="单门课的作业列表")
    s.add_argument("course", help="课名关键词")
    s.add_argument("--clazzid", default="",
                   help="同名多班时按班号选课（courses 输出里的 clazzid）")
    s.add_argument("--json", action="store_true", help="输出 JSON（脚本/agent 友好）")
    s.set_defaults(fn=cmd_hw_ls)

    s = sub.add_parser("hw-info", help="单份作业详情（题量/满分/时间/得分）")
    s.add_argument("course", help="课名关键词")
    s.add_argument("index", type=int, help="作业序号（hw-ls 输出里的序号）")
    s.add_argument("--clazzid", default="",
                   help="同名多班时按班号选课（courses 输出里的 clazzid）")
    s.add_argument("--json", action="store_true", help="输出 JSON（脚本/agent 友好）")
    s.set_defaults(fn=cmd_hw_info)

    s = sub.add_parser("hw-questions", help="预览题干、选项和题图")
    s.add_argument("course", help="课名关键词")
    s.add_argument("index", type=int, help="hw-ls 中的作业序号")
    s.add_argument("--clazzid", default="", help="同名课程的班号")
    s.add_argument("--title", default="", help="核对原样作业标题")
    s.add_argument("--images", metavar="DIR", help="将题图保存到指定目录，默认只显示占位")
    s.add_argument("--attachment", default="", metavar="REF", help="下载本题预览列出的一个教师附件，须核对 --title")
    s.add_argument("--save-dir", default="", metavar="DIR", help="所选附件的保存目录")
    s.add_argument("--json", action="store_true", help="输出 JSON")
    s.set_defaults(fn=cmd_hw_questions)

    s = sub.add_parser("active", help="课堂活动记录（签到/随堂测验/投票/抢答）")
    s.add_argument("course", help="课名关键词")
    s.add_argument("--clazzid", default="", help="同名多班时按班号选课")
    s.add_argument("--ongoing", action="store_true", help="只看进行中的活动")
    s.add_argument("--json", action="store_true", help="输出 JSON（脚本/agent 友好）")
    s.set_defaults(fn=cmd_active)

    s = sub.add_parser("course-notice", help="课程公告与课程介绍")
    s.add_argument("course", help="课名关键词")
    s.add_argument("--clazzid", default="", help="同名多班时按班号选课")
    s.add_argument("--json", action="store_true", help="输出 JSON（脚本/agent 友好）")
    s.set_defaults(fn=cmd_course_notice)

    s = sub.add_parser("wrong", help="课程错题集")
    s.add_argument("course", help="课名关键词")
    s.add_argument("--clazzid", default="", help="同名多班时按班号选课")
    s.add_argument("--kw", default="", help="按关键词搜索错题")
    s.add_argument("--type", default="", help="按题型编号过滤")
    s.add_argument("--json", action="store_true", help="输出 JSON（脚本/agent 友好）")
    s.set_defaults(fn=cmd_wrong)

    s = sub.add_parser("exam", help="考试安排（本学期）")
    s.add_argument("--all", action="store_true", help="显示全部（含往年）")
    s.add_argument("--course", default="", help="按考试名关键词过滤")
    s.add_argument("--json", action="store_true", help="输出 JSON（脚本/agent 友好）")
    s.set_defaults(fn=cmd_exam)

    s = sub.add_parser("notice", help="通知中心")
    s.add_argument("--unread", action="store_true", help="只看未读")
    s.add_argument("--full", action="store_true", help="显示通知正文")
    s.add_argument("--kw", default="", help="按关键词过滤（标题+正文）")
    s.add_argument("--type", default="", help="按附件类型过滤（如 work/exam/file）")
    s.add_argument("--limit", type=int, default=20, help="条数（默认 20，最大 100）")
    s.add_argument("--json", action="store_true", help="输出 JSON（脚本/agent 友好）")
    s.set_defaults(fn=cmd_notice)

    s = sub.add_parser("progress", help="任务点进度（本学期）")
    s.add_argument("--all-courses", action="store_true", help="全部课")
    s.add_argument("--all", action="store_true", help="同时显示已完成的课程")
    s.add_argument("--json", action="store_true", help="输出 JSON（脚本/agent 友好）")
    s.set_defaults(fn=cmd_progress)

    s = sub.add_parser("chapters", help="章节任务点明细（哪章还没刷完）")
    s.add_argument("course", help="课名关键词")
    s.add_argument("--clazzid", default="", help="同名多班时按班号选课")
    s.add_argument("--todo", action="store_true",
                   help="只看有待任务点的小节")
    s.add_argument("--json", action="store_true", help="输出 JSON（脚本/agent 友好）")
    s.set_defaults(fn=cmd_chapters)

    s = sub.add_parser("materials", help="课程资料区")
    s.add_argument("course", help="课名关键词")
    s.add_argument("--clazzid", default="", help="同名多班时按班号选课")
    s.add_argument("--folder", type=int, default=0, help="文件夹 data_id（下钻指定文件夹）")
    s.add_argument("--enc", default="", help="文件夹 enc 签名（与 --folder 配合使用）")
    s.add_argument("--find", default="", help="递归搜索关键词")
    s.add_argument("--depth", type=int, default=3)
    s.add_argument("--json", action="store_true", help="输出 JSON（脚本/agent 友好）")
    s.set_defaults(fn=cmd_materials)

    s = sub.add_parser("download", help="下载课程资料")
    s.add_argument("course", help="课名关键词")
    s.add_argument("--clazzid", default="", help="同名多班时按班号选课")
    s.add_argument("--id", type=int, default=0, help="data_id（materials 输出里的编号）")
    s.add_argument("--find", default="", help="按文件名关键词取第一个匹配")
    s.add_argument("--dir", default=".", help="保存目录")
    s.add_argument("--name", "-o", default="", help="自定义保存文件名")
    s.add_argument("--code", default="", help="反爬验证码（触发 9010 拦截后人工识读传入）")
    s.set_defaults(fn=cmd_download)

    s = sub.add_parser("pan", help="个人云盘")
    s.add_argument("folder", nargs="?", default="", help="文件夹 id（留空根目录）")
    s.add_argument("--json", action="store_true", help="输出 JSON（脚本/agent 友好）")
    s.set_defaults(fn=cmd_pan)

    s = sub.add_parser("pan-dl", help="下载个人云盘单个文件（<500MB）")
    s.add_argument("file_id", help="文件 id（xxt pan 输出中的编号）")
    s.add_argument("--folder", default="", help="所在文件夹 id（留空为根目录）")
    s.add_argument("--dir", default=".", help="保存目录")
    s.add_argument("--name", "-o", default="", help="自定义保存文件名")
    s.add_argument("--json", action="store_true", help="输出 JSON（脚本/agent 友好）")
    s.set_defaults(fn=cmd_pan_dl)

    s = sub.add_parser("ics", help="导出全学期课表 .ics")
    s.add_argument("-o", "--output", default="课表.ics")
    s.set_defaults(fn=cmd_ics)
    return p


def main(argv=None) -> int:
    _setup_console()
    args = build_parser().parse_args(argv)
    # 管道消费自动 JSON（对标 tamnd/bili-cli：非 TTY 默认机器格式）；
    # XXT_TABLE=1 可强制表格。带 --json 的命令才翻转；显式 --grid
    # 的用户明确要网格，隐式管道行为不得覆盖显式 flag。
    import os
    if (not sys.stdout.isatty() and hasattr(args, "json")
            and os.environ.get("XXT_TABLE") is None
            and not getattr(args, "grid", False)):
        args.json = True
    try:
        return args.fn(args)
    except KeyboardInterrupt:
        print()
        return 130
    except SystemExit:
        raise
    except Exception as e:  # noqa: BLE001
        print(_c(f"出错了：{e}", "red"), file=sys.stderr)
        # 退出码语义：0 成功 / 1 一般错误 / 2 未登录 / 3 触发 9010 反爬
        # / 130 Ctrl+C——脚本和 agent 可精确分支
        return 3 if "9010" in str(e) else 1


if __name__ == "__main__":
    raise SystemExit(main())
