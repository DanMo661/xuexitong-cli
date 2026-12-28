# -*- coding: utf-8 -*-
"""课表缓存与日程计算公共层，供 CLI 与 MCP 平级复用。"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path


def data_dir() -> Path:
    """统一数据目录，优先 XXT_HOME，与 ChaoxingClient 保持一致。"""
    from .client import resolve_data_dir
    return resolve_data_dir()


def cached_schedule(max_age_h: float | None = None,
                    path: Path | None = None) -> dict | None:
    """读取本地课表缓存，零网络请求；max_age_h 给定时校验 saved_at 时效。"""
    store = path or (data_dir() / "store.json")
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


def term_schedule(cli) -> dict:
    """获取全学期课表，优先命中本地缓存，未命中时在线拉取并原子回写 store.json。"""
    sc = cached_schedule()
    if sc is not None:
        return sc
    sc = cli.fetch_schedule_full()
    try:
        from .client import atomic_write_json
        store = data_dir() / "store.json"
        d = json.loads(store.read_text(encoding="utf-8")) \
            if store.exists() else {}
        sc["saved_at"] = dt.datetime.now().isoformat(timespec="seconds")
        d["schedule_cache"] = sc
        atomic_write_json(store, d)
    except Exception:
        pass
    return sc


def active_names(sc: dict) -> set[str]:
    """提取课表中的非空课程名集合。"""
    return {n for n in ((l.get("name") or "").strip()
                        for l in sc.get("lessons", [])) if n}


def term_start(sc: dict):
    """提取课表学期首周周一日期。"""
    from .client import ms_to_date
    fw = (sc.get("curriculum") or {}).get("firstWeekDate")
    return ms_to_date(int(fw)) if fw else None


def current_week(sc: dict, today: dt.date) -> int:
    """根据 firstWeekDate 推算当前教学周，越界或缺失时回退服务端周数。"""
    from .client import ms_to_date
    fw = (sc.get("curriculum") or {}).get("firstWeekDate")
    if fw:
        w = (today - ms_to_date(int(fw))).days // 7 + 1
        maxw = int(sc.get("curriculum", {}).get("maxWeek") or 0)
        if w >= 1 and (not maxw or w <= maxw):
            return w
    cur = sc.get("curriculum", {})
    return int(cur.get("realCurrentWeek") or cur.get("currentWeek") or 0)


def lesson_times(sc: dict):
    """解析课表节次起止时间表。"""
    from .client import parse_section_times
    return parse_section_times(
        (sc.get("curriculum") or {}).get("lessonTimeConfigArray"))


def day_rows(lessons, times, monday: dt.date):
    """把一周课程列表展开为按时间排序的元组列表。"""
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


def today_rows(sc: dict):
    """返回今天的课程安排行，与 day_rows 结构一致。"""
    from .client import ms_to_date, expand_weeks
    cur = sc.get("curriculum", {})
    today = dt.date.today()
    week = current_week(sc, today)
    lessons = [l for l in sc.get("lessons", [])
               if not l.get("weeks") or week in expand_weeks(l["weeks"])]
    fw = cur.get("firstWeekDate")
    monday = ms_to_date(int(fw)) + dt.timedelta(days=(week - 1) * 7) if fw \
        else today - dt.timedelta(days=today.weekday())
    times = lesson_times(sc)
    return [r for r in day_rows(lessons, times, monday)
            if r[1].date() == today]


def fmt_countdown(minutes: int) -> str:
    """将分钟数格式化为易读倒计时文本。"""
    if minutes < 60:
        return f"{minutes} 分钟"
    if minutes < 1440:
        h, m = divmod(minutes, 60)
        return f"{h} 小时 {m} 分" if m else f"{h} 小时"
    d, m = divmod(minutes, 1440)
    h = m // 60
    return f"{d} 天 {h} 小时" if h else f"{d} 天"


def next_lesson(sc: dict, now: dt.datetime, horizon_days: int = 14):
    """查找接下来 horizon_days 天内的下一节课，跨天跨周零网络。"""
    from .client import ms_to_date, expand_weeks
    cur = sc.get("curriculum", {})
    today = now.date()
    base_week = current_week(sc, today)
    if base_week < 1:
        return None
    fw = cur.get("firstWeekDate")
    times = lesson_times(sc)
    for off in range(0, horizon_days + 1):
        day = today + dt.timedelta(days=off)
        week = base_week + (off + today.weekday()) // 7
        monday = ms_to_date(int(fw)) + dt.timedelta(days=(week - 1) * 7) \
            if fw else day - dt.timedelta(days=day.weekday())
        lessons = [l for l in sc.get("lessons", [])
                   if not l.get("weeks") or week in expand_weeks(l["weeks"])]
        rows = [r for r in day_rows(lessons, times, monday)
                if r[1].date() == day and r[1] > now]
        if rows:
            _, s, e, name, loc, tea = rows[0]
            return off, s, e, name, loc, tea
    return None
