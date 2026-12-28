# -*- coding: utf-8 -*-
"""CLI 终端配色、东亚字符宽度对齐、JSON 序列化与纯函数渲染层。"""

from __future__ import annotations

import ctypes
import datetime as dt
import json
import os
import re
import sys
import unicodedata

from . import schedule

_RESET = "\033[0m"
_ANSI_RE = re.compile(r"\033\[[0-9;]*m")
# 深浅终端双高对比语义色，避开浅底难以辨认的标准黄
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

_COLOR = sys.stdout.isatty()


def setup_console() -> None:
    """初始化控制台 ANSI 支持、UTF-8 输出编码以及 NO_COLOR / FORCE_COLOR 开关。"""
    global _COLOR
    try:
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
    if os.environ.get("NO_COLOR"):
        _COLOR = False
    elif os.environ.get("FORCE_COLOR"):
        _COLOR = True


def c(text, *styles) -> str:
    """按当前颜色开关为文本包裹 ANSI 语义色码。"""
    if not _COLOR:
        return str(text)
    codes = [_CODES[s] for s in styles if s and s in _CODES]
    if not codes:
        return str(text)
    return "".join(f"\033[{code}m" for code in codes) + str(text) + _RESET


def char_width(ch: str) -> int:
    """返回单个字符的终端显示宽度：东亚宽字符 2、组合字符 0、其余 1。"""
    if unicodedata.combining(ch) or unicodedata.category(ch) in ("Mn", "Me", "Cf"):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def w(s: str) -> int:
    """计算剥离 ANSI 色码后的终端显示宽度。"""
    plain = _ANSI_RE.sub("", str(s))
    return sum(char_width(ch) for ch in plain)


def clip(s: str, width: int) -> str:
    """按终端显示宽度截断字符串并追加省略号，防止超长文本顶穿表格。"""
    s = str(s)
    if w(s) <= width:
        return s
    out, used = [], 0
    limit = max(0, width - 2)
    for ch in s:
        cw = char_width(ch)
        if used + cw > limit:
            break
        out.append(ch)
        used += cw
    return "".join(out) + "…"


def pad(s: str, width: int, right: bool = True) -> str:
    """按终端显示宽度在右侧或左侧补齐空格。"""
    gap = max(0, width - w(s))
    return s + " " * gap if right else " " * gap + s


def row(cells, widths) -> str:
    """按给定列宽拼接一行表格文本并去掉行尾多余空格。"""
    return "  ".join(pad(cell, width) for cell, width in zip(cells, widths)).rstrip()


def progress_bar(done: int, total: int, width: int = 16,
                 fill_style: str = "green") -> str:
    """渲染已完成与未完成对比的细线进度条。"""
    ratio = max(0.0, min(1.0, done / max(total, 1)))
    filled = round(ratio * width)
    return c("━" * filled, fill_style) + c("─" * (width - filled), "gray")


def jdt(d) -> str | None:
    """将 datetime 转为统一 JSON 时间字符串，None 原样返回。"""
    return f"{d:%Y-%m-%d %H:%M}" if d else None


def print_json(items) -> None:
    """向标准输出打印缩进 UTF-8 JSON。"""
    print(json.dumps(items, ensure_ascii=False, indent=2))


def stderr(msg) -> None:
    """向标准错误输出红色告警或错误文本。"""
    print(c(msg, "red"), file=sys.stderr)


# ---------------------------------------------------------------- 纯函数命令渲染

def hw_status_style(status: str) -> tuple[str, str]:
    """将作业状态映射为显示文本与语义颜色。"""
    from .client import is_homework_pending

    s = (status or "").strip()
    if not s:
        return "未知", "gray"
    if not is_homework_pending(s):
        return s, "green"
    return (s, "red") if "已截止" in s else (s, "yellow")


def hw_ls_lines(data: dict) -> list[str]:
    """将单课作业列表渲染为对齐表格行。"""
    widths = [4, 36, 12]
    lines = [row(["序号", "作业", "状态"], widths)]
    for it in data.get("items") or []:
        st, color = hw_status_style(it.get("status"))
        lines.append(
            pad(str(it.get("index") or "?"), widths[0])
            + "  "
            + pad(clip(it.get("title") or "?", widths[1]), widths[1])
            + "  "
            + c(pad(st, widths[2]).rstrip(), color)
        )
    return lines


def hw_info_lines(d: dict) -> list[str]:
    """将单份作业详情渲染为键值展示行，缺省字段显示短横线。"""
    def v(key):
        s = d.get(key)
        return str(s) if s not in (None, "") else "—"

    st, color = hw_status_style(d.get("status"))
    start, end = d.get("start_time"), d.get("deadline")
    span = f"{start} 至 {end}" if start and end else (start or end or "—")
    rows = [
        ("作业", clip(v("title"), 56)),
        ("状态", c(st, color)),
        ("题量", v("question_count")),
        ("满分", v("full_score")),
        ("作答时间", span),
        ("得分", v("score")),
    ]
    return [row([k, val], [10, 44]) for k, val in rows]


def status_lines(info: dict) -> list[str]:
    """将本地状态快照渲染为终端文本行。"""
    root = info["root"]
    xxt_home = info["xxt_home"] or ""
    env_cred = info["env_credentials"]
    cfg_path = info["config_path"]
    lines = [c("xuexitong-cli 状态", "bold")]
    dir_s = f"{root}" + (c("  [XXT_HOME]", "cyan") if xxt_home else "")
    lines.append(row(["数据目录", dir_s], [18, 56]))
    if env_cred and info["config"]:
        cred_s = c("环境变量 + config.json ✓", "green")
    elif env_cred:
        cred_s = c("环境变量 CHAOXING_PHONE/PASSWORD ✓", "green")
    elif info["config"]:
        cred_s = c(f"已配置 ✓ ({cfg_path})", "green")
    else:
        cred_s = c(f"缺失（未设环境变量，且无 {cfg_path}）", "yellow")
    lines.append(row(["登录凭据", cred_s], [18, 56]))
    ck_s = c("无（首次登录会生成）", "dim")
    if info.get("cookies"):
        ck_s = f"存在（{info.get('cookies_age_h', '?')} 小时前保存）"
    lines.append(row(["会话 cookies", ck_s], [18, 56]))
    if "lessons" in info:
        lines.append(row(["课表缓存", f"{info.get('lessons', 0)} 节课，存于 {info.get('schedule_cache')}"], [18, 56]))
        lines.append(row(["当前教学周", f"第 {info.get('week', '?')} 周（学期始 {info.get('term_start')}）"], [18, 56]))
    else:
        lines.append(row(["课表缓存", "无（跑一次 today/week 自动建立）"], [18, 56]))
    if "login_ok" in info:
        probe_s = (
            c("OK：" + str(info.get("name")), "green")
            if info["login_ok"] else c("失败", "red")
        )
        lines.append(row(["登录探测", probe_s], [18, 56]))
    else:
        lines.append(c("  （--probe 可真探测登录态，默认零网络）", "dim"))
    return lines


def courses_lines(
    rows: list[dict],
    active_fn,
    *,
    is_manual: bool,
    has_schedule: bool,
) -> list[str]:
    """将课程列表及本学期星标渲染为终端表格行。"""
    active_cnt = sum(1 for item in rows if active_fn(item))
    hint = (
        f"本学期 {active_cnt} 门，★=课表内"
        if has_schedule else "无课表缓存，运行 xxt refresh 可标出本学期 ★"
    )
    if is_manual:
        hint = f"本学期 {active_cnt} 门，★=手选"
    lines = [c(f"共 {len(rows)} 门课（{hint}）", "dim")]
    has_teacher = any(item.get("teacher") for item in rows)
    header = f"  {pad('课程', 34)}"
    if has_teacher:
        header += pad("任课老师", 16)
    header += " courseid/clazzid"
    lines.append(c(header, "bold"))
    lines.append(c("─" * (69 if has_teacher else 53), "dim"))
    for item in rows:
        tag = c("★", "green") if active_fn(item) else " "
        line = f"{tag} {pad(clip(item['name'], 32), 34)}"
        if has_teacher:
            line += pad(clip(item.get("teacher") or "", 16), 16)
        line += " " + c(f"{item['courseid']}/{item['clazzid']}", "dim")
        lines.append(line)
    return lines


def today_lines(rows: list, today: dt.date, week: int, now: dt.datetime) -> list[str]:
    """将今日课表及上课进度渲染为终端文本行。"""
    wd = "一二三四五六日"[today.weekday()]
    done_cnt = sum(1 for _, s, e, *_ in rows if e < now)
    left_cnt = len(rows) - done_cnt
    summary = f" · 共 {len(rows)} 节（已结束 {done_cnt} · 剩余 {left_cnt}）" if rows else ""
    lines = [
        c(f"{today:%Y-%m-%d} 周{wd}", "bold")
        + " "
        + c(f"第 {week} 教学周", "cyan")
        + c(summary, "dim")
    ]
    if not rows:
        lines.append(c("今天没有课 ✓", "green"))
        return lines
    widths = [11, 30, 18, 10]
    lines.append(c(row(["时间", "课程", "教室", "老师"], widths) + "  状态", "dim"))
    lines.append(c("─" * 82, "dim"))
    for _, s, e, name, loc, tea in rows:
        if s <= now <= e:
            span = max(1.0, (e - s).total_seconds())
            pct = int(max(0, min(100, (now - s).total_seconds() / span * 100)))
            state = (
                c("进行中", "green")
                + " "
                + progress_bar(pct, 100, width=8, fill_style="green")
                + c(f" {pct}%", "dim")
            )
        elif e < now:
            state = c("已结束", "gray")
        else:
            state = c("未开始", "dim")
        lines.append(
            row([f"{s:%H:%M}-{e:%H:%M}", clip(name, 28), clip(loc, 16), clip(tea, 10)], widths)
            + "  "
            + state
        )
    return lines


def next_lesson_lines(hit, now: dt.datetime) -> list[str]:
    """将下一节课信息与倒计时渲染为终端文本行。"""
    if not hit:
        return [c("未来两周没有课（假期/课表未排）✓", "green")]
    off, s, e, name, loc, tea = hit
    when = schedule.relative_day_label(off)
    wd = "一二三四五六日"[s.weekday()]
    line = f"{c(name, 'bold')}  {s:%H:%M}-{e:%H:%M}（{when} 周{wd} {s:%m/%d}）"
    tail = " · ".join(x for x in (loc, tea) if x)
    if tail:
        line += f" · {tail}"
    mins = int((s - now).total_seconds() // 60)
    return [line, "还有 " + c(schedule.fmt_countdown(mins), "cyan")]


def week_lines(rows: list, week: int, monday: dt.date, today: dt.date) -> list[str]:
    """将整周课表按天分组渲染为终端文本行。"""
    lines = [
        c(f"第 {week} 教学周", "bold")
        + " "
        + c(f"{monday:%m/%d} – {monday + dt.timedelta(days=6):%m/%d}", "cyan")
    ]
    if not rows:
        lines.append(c("这一周没有课", "green"))
        return lines
    last_dow = 0
    for dow, s, e, name, loc, tea in rows:
        if dow != last_dow:
            day = monday + dt.timedelta(days=dow - 1)
            wd = "一二三四五六日"[dow - 1]
            line = c(f"周{wd} {day:%m/%d}", "yellow")
            if day == today:
                line += c(" ·今天", "cyan")
            lines.append(line)
            last_dow = dow
        lines.append(
            f"  {s:%H:%M}-{e:%H:%M}  {pad(clip(name, 24), 24)}"
            f"{pad(clip(loc, 14), 14)}{tea}"
        )
    return lines


def hw_deadlines_lines(rows: list[dict], now: dt.datetime) -> list[str]:
    """将待交作业截止看板渲染为终端表格行。"""
    widths = [16, 12, 22, 40]
    lines = [row(["截止", "剩余", "课程", "作业"], widths)]
    for r in rows:
        d = r.get("deadline_dt")
        if d is None:
            dl, left = "未知", c("—", "gray")
        else:
            dl = f"{d:%m-%d %H:%M}"
            delta = (d - now).total_seconds()
            if delta < 0:
                left = c("已过期", "red")
            elif delta < 86400:
                left = c(f"{int(delta // 3600)} 小时", "red")
            elif delta < 3 * 86400:
                left = c(f"{int(delta // 86400)} 天", "yellow")
            else:
                left = f"{int(delta // 86400)} 天"
        lines.append(row([dl, left, clip(r["course"], 22), clip(r["title"], 40)], widths))
    return lines


def exam_lines(
    rows: list[dict],
    start: dt.date | None,
    all_exams: bool,
    now: dt.datetime,
) -> list[str]:
    """将考试列表渲染为终端表格行。"""
    lines: list[str] = []
    if start and not all_exams:
        lines.append(c(f"（只显示 {start:%Y-%m-%d} 开学后的考试；--all 看全部）", "dim"))
    elif not start and not all_exams:
        lines.append(c("（无课表缓存，学期过滤未生效，往年考试也在内；先跑一次 xxt today 建缓存）", "dim"))
    if not rows:
        lines.append(c("没有考试安排", "green"))
        return lines
    widths = [22, 17, 8, 10, 8]
    tfmt = "%y-%m-%d %H:%M" if all_exams else "%m-%d %H:%M"
    lines.append(c(row(["考试", "时间", "时长", "状态", "分数"], widths), "bold"))
    lines.append(c("─" * 73, "dim"))
    for r in rows:
        st_raw = clip(r.get("status") or "?", 10)
        if r["start"] <= now <= r["end"] or "进行中" in st_raw:
            st = c(st_raw, "bold", "red")
        elif r["start"] > now or "未开始" in st_raw:
            days = (r["start"].date() - now.date()).days
            st = c(st_raw, "yellow" if days <= 3 else "cyan")
        else:
            st = c(st_raw, "gray")
        sc_raw = str(r.get("score") or "").strip()
        sc_txt = (
            c(f"{sc_raw} 分", "green")
            if re.fullmatch(r"\d+(?:\.\d+)?", sc_raw) else c("—", "gray")
        )
        lines.append(
            row([clip(r["name"], 22), f"{r['start']:{tfmt}}", f"{r['durationMin']}分", st, sc_txt], widths)
        )
    return lines


def notice_lines(items: list[dict], *, full: bool = False) -> list[str]:
    """将通知列表渲染为终端文本行。"""
    lines: list[str] = []
    for it in items:
        head = c("●", "cyan") if it["unread"] else c("·", "gray")
        atts = it["attachments"]
        att_tag = ""
        if atts:
            kinds = ",".join(dict.fromkeys(x["kind"] for x in atts))
            att_tag = " " + c(f"[{kinds}]", "yellow")
        lines.append(f"{head} {it['title']}{att_tag}")
        lines.append(c(f"   {it['sender']} · {it['time']}", "dim"))
        for att in atts:
            if att.get("title"):
                lines.append(c(f"   📎 [{att['kind']}] {att['title']}", "dim"))
        if full:
            body = it["content"].strip()
            if body:
                lines.append(f"   {body}")
                lines.append("")
    return lines


def progress_lines(items: list[dict]) -> list[str]:
    """将全课程任务点进度渲染为带进度条的终端行。"""
    lines: list[str] = []
    for r in items:
        done, total = r.get("done") or 0, r.get("total") or 0
        left = max(0, total - done)
        bar = progress_bar(done, max(1, total), width=14, fill_style="green")
        tail = (
            c("已完成 ✓", "green")
            if left == 0 else c(f"差 {left} 个", "yellow" if left < 5 else "red")
        )
        lines.append(f"{pad(clip(r['course'], 28), 30)} {bar} {pad(f'{done}/{total}', 7, right=False)} {tail}")
    return lines


def chapters_lines(
    course_name: str,
    prog,
    nodes: list,
    *,
    todo_only: bool = False,
) -> list[str]:
    """将单门课章节任务点明细树渲染为终端文本行。"""
    lines = [
        c(course_name, "bold")
        + " "
        + c(f"任务点 {prog[0]}/{prog[1]}" if prog else "（无总进度）", "cyan")
    ]
    if prog:
        bar = progress_bar(prog[0], prog[1], width=16, fill_style="green")
        left = prog[1] - prog[0]
        tail = c(f" 差 {left} 个", "red") if left else c(" 全部完成 ✓", "green")
        lines.append(f"{bar}{tail}")
    shown = 0
    for lvl, text in nodes:
        pending = "待完成" in text
        if todo_only and (lvl == 0 or not pending):
            continue
        if lvl == 0:
            lines.append(c(text, "bold", "cyan"))
        elif pending:
            lines.append(c(text, "red"))
        elif "已完成" in text:
            lines.append(c(text, "dim"))
        else:
            lines.append(text)
        shown += 1
    if not shown:
        done_all = bool(prog) and prog[0] >= prog[1]
        lines.append(
            c("没有待完成的任务点 ✓" if done_all else "（没有章节内容）",
              "green" if done_all else "dim")
        )
    elif todo_only:
        n_left = sum(1 for lvl, t in nodes if lvl == 1 and "待完成" in t)
        lines.append(c(f"\n共 {n_left} 个小节有待完成任务点", "dim"))
    return lines


def activities_lines(
    course_name: str,
    items: list[dict],
    *,
    ongoing_only: bool = False,
) -> list[str]:
    """将课程课堂活动列表渲染为终端表格行。"""
    lines = [c(course_name, "bold") + " " + c(f"课堂活动 {len(items)} 项", "cyan")]
    if not items:
        lines.append(c("（没有进行中的活动）" if ongoing_only else "（暂无课堂活动记录）", "dim"))
        return lines
    widths = [12, 26, 8, 8, 16]
    lines.append(c(row(["类型", "名称", "状态", "参与", "时间"], widths), "dim"))
    lines.append(c("─" * 78, "dim"))
    for it in items:
        st = c("进行中", "bold", "red") if it["status_code"] == 1 else c(it["status"], "gray")
        part = c("已参与", "green") if it["participated"] else c("未参与", "yellow")
        lines.append(
            row([clip(it["type_name"], 12), clip(it["title"], 26), st, part, clip(it["time"] or "—", 16)], widths)
        )
    return lines


def digest_json(brief: dict) -> dict:
    """将每日简报聚合结果转为 CLI --json 契约字典。"""
    now = brief["now"]
    today = brief["today"]
    nxt = brief["next_lesson"]
    return {
        "date": f"{today:%Y-%m-%d}",
        "week": brief["week"],
        "offline": bool(brief["offline"]),
        "today": [
            {
                "start": jdt(s),
                "end": jdt(e),
                "name": name,
                "location": loc,
                "teacher": tea,
                "state": schedule.lesson_state(s, e, now),
            }
            for _, s, e, name, loc, tea in brief["today_rows"]
        ],
        "next": None if not nxt else {
            "name": nxt[3],
            "start": jdt(nxt[1]),
            "end": jdt(nxt[2]),
            "location": nxt[4],
            "teacher": nxt[5],
            "daysAhead": nxt[0],
            "minutesLeft": int((nxt[1] - now).total_seconds() // 60),
        },
        "deadlines": [
            {
                "course": r["course"],
                "title": r["title"],
                "status": r["status"],
                "deadline": jdt(r.get("deadline_dt")) or r.get("deadline"),
            }
            for r in brief["hw_rows"]
        ],
        "deadline_errors": brief["hw_failed"],
        "notices": [
            {
                "title": it["title"],
                "sender": it["sender"],
                "time": it["time"],
                "unread": it["unread"],
                "summary": it["content"][:120],
                "attachments": it["attachments"],
            }
            for it in brief["notices"]
        ],
    }


def digest_lines(brief: dict, *, days: int, notice_limit: int) -> list[str]:
    """将每日简报聚合结果渲染为终端文本行。"""
    now = brief["now"]
    today = brief["today"]
    week = brief["week"]
    today_rows = brief["today_rows"]
    nxt = brief["next_lesson"]
    hw_rows = brief["hw_rows"]
    hw_failed = brief["hw_failed"]
    notices = brief["notices"]

    wd = "一二三四五六日"[today.weekday()]
    mode_tag = " · 离线模式" if brief["offline"] else ""
    lines = [
        c(f"学习通今日简报 · {today:%Y-%m-%d} 周{wd}", "bold")
        + " "
        + c((f"第 {week} 周" if week else "无课表缓存") + mode_tag, "cyan"),
        c("\n[今日课表]", "bold"),
    ]
    if not brief["has_schedule"]:
        lines.append(c("  无本地课表缓存（运行 xxt refresh 同步）", "dim"))
    elif not today_rows:
        lines.append(c("  今天没有课 ✓", "green"))
    else:
        for _, s, e, name, loc, tea in today_rows:
            state = schedule.lesson_state(s, e, now)
            st = (
                c(state, "green") if state == "进行中"
                else (c(state, "gray") if state == "已结束" else c(state, "dim"))
            )
            lines.append(f"  {s:%H:%M}-{e:%H:%M}  {clip(name, 26)}  {clip(loc, 14)}  {st}")

    if nxt:
        off, s, e, name, loc, tea = nxt
        when = schedule.relative_day_label(off)
        mins = int((s - now).total_seconds() // 60)
        lines.append(
            c("\n[下一节课]", "bold")
            + f" {name} {s:%H:%M}-{e:%H:%M}（{when} · 还有 {schedule.fmt_countdown(mins)}）"
        )

    if not brief["offline"]:
        lines.append(c(f"\n[待交作业（含已过期，未来 {days} 天窗）]", "bold"))
        if not hw_rows and not hw_failed:
            lines.append(c("  没有待交作业 ✓", "green"))
        else:
            for r in hw_rows[:10]:
                d = r.get("deadline_dt")
                dl = f"{d:%m-%d %H:%M}" if d else (r.get("deadline") or "截止未知")
                lines.append(f"  {dl:<14} {clip(r['course'], 18)} · {clip(r['title'], 32)}")
            if len(hw_rows) > 10:
                lines.append(c(f"  … 其余 {len(hw_rows) - 10} 项略（完整列表见 xxt hw）", "dim"))

        if notice_limit > 0:
            lines.append(c(f"\n[最新通知（{len(notices)} 条）]", "bold"))
            if not notices:
                lines.append(c("  暂无通知", "dim"))
            for it in notices:
                mark = c("●", "cyan") if it["unread"] else c("·", "gray")
                lines.append(f"  {mark} {clip(it['title'], 42)}  " + c(f"{it['time']}", "dim"))
    return lines
