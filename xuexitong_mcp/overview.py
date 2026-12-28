# -*- coding: utf-8 -*-
"""跨课程查询、范围筛选、状态快照与简报聚合公共层，供 CLI 与 MCP 共用。"""

from __future__ import annotations

import datetime as dt
import os

from . import schedule, term
from .homework_scan import ScanPaused


def local_status(today: dt.date | None = None) -> dict:
    """收集本机数据目录、凭据来源、会话文件与课表缓存状态，零网络请求。"""
    root = schedule.data_dir()
    xxt_home = os.environ.get("XXT_HOME") or ""
    env_cred = bool(os.environ.get("CHAOXING_PHONE")
                    and os.environ.get("CHAOXING_PASSWORD"))
    cfg_path = root / "config.json"
    ck = root / "session_cookies.json"
    info: dict = {
        "root": str(root),
        "xxt_home": xxt_home or None,
        "config_path": str(cfg_path),
        "config": cfg_path.exists(),
        "env_credentials": env_cred,
        "cookies": ck.exists(),
    }
    if ck.exists():
        try:
            age_sec = (
                dt.datetime.now() - dt.datetime.fromtimestamp(ck.stat().st_mtime)
            ).total_seconds()
            info["cookies_age_h"] = round(age_sec / 3600, 1)
        except OSError:
            pass
    sc = schedule.cached_schedule()
    if sc:
        day = today or dt.date.today()
        info["schedule_cache"] = sc.get("saved_at")
        info["week"] = schedule.current_week(sc, day)
        ts = schedule.term_start(sc)
        info["term_start"] = f"{ts:%Y-%m-%d}" if ts else None
        info["lessons"] = len(sc.get("lessons") or [])
    return info


def resolve_course_scope(
    client,
    *,
    current_term_only: bool | None,
    course: str = "",
    allow_schedule_fetch: bool = False,
    pushdown_course: bool = False,
) -> term.ManualTerm | set[str] | None:
    """解析作业与进度总览的课程范围，优先本账号手选名单，未手选时按需回退课表。"""
    if current_term_only is False:
        return None
    manual = term.load(client)
    if manual is not None:
        return manual
    if not current_term_only or (course and not pushdown_course):
        return None
    if allow_schedule_fetch:
        sc = schedule.term_schedule(client)
    else:
        sc = schedule.cached_schedule()
        if sc is None:
            raise ValueError(
                "本地尚无课表缓存，为避免误扫全部历史课程已停止；"
                "请先用 list_term_courses 和 set_term_courses 手选，或运行 xxt refresh。"
            )
    names = schedule.active_names(sc)
    if course and pushdown_course:
        kw = course.casefold()
        matched = {n for n in names if kw in n.casefold()}
        if not matched:
            raise ValueError(
                f"本学期课表里没有包含「{course}」的课"
                f"（--all-courses 可看全部课）"
            )
        return matched
    return names


def dedupe_progress_rows(rows: list[dict]) -> list[dict]:
    """对同名多班任务点行按 total 优先、done 次之去重，并按未完成数降序排列。"""
    best: dict[str, dict] = {}
    for r in rows:
        old = best.get(r["course"])
        if old is None or ((r.get("total") or -1), (r.get("done") or -1)) > (
            (old.get("total") or -1), (old.get("done") or -1)
        ):
            best[r["course"]] = r
    deduped = list(best.values())
    deduped.sort(
        key=lambda r: ((r.get("total") or 0) - r["done"]) if r.get("done") is not None else -1,
        reverse=True,
    )
    return deduped


def query_progress_overview(
    client,
    *,
    current_term_only: bool | None,
    allow_schedule_fetch: bool = False,
    include_completed: bool = True,
) -> dict:
    """查询全课程任务点进度并完成范围解析、去重、排序与失败分组。"""
    scope = resolve_course_scope(
        client,
        current_term_only=current_term_only,
        allow_schedule_fetch=allow_schedule_fetch,
    )
    raw_rows = client.fetch_progress_overview(only_courses=scope)
    rows = dedupe_progress_rows(raw_rows)
    failed = [r for r in rows if r.get("done") is None]
    ok_rows = [r for r in rows if r.get("done") is not None]
    if include_completed:
        items = ok_rows
    else:
        items = [r for r in ok_rows if r.get("total") and r["total"] > (r.get("done") or 0)]
    return {
        "scope": scope,
        "is_manual": isinstance(scope, term.ManualTerm),
        "rows": rows,
        "items": items,
        "failed": failed,
        "ok_count": len(ok_rows),
    }


def query_homework_deadlines(
    client,
    *,
    course: str = "",
    horizon_days: int = 90,
    current_term_only: bool | None = None,
    refresh: bool = False,
    resume: bool = False,
    allow_schedule_fetch: bool = False,
    pushdown_course: bool = False,
) -> dict:
    """查询待交作业截止看板，统一处理课程范围、验证暂停与拉取失败列表。"""
    days = int(horizon_days)
    if days < 1:
        raise ValueError("horizon_days 至少为 1")
    if refresh and resume:
        raise ValueError("refresh 与 resume 不能同时使用")
    scope = resolve_course_scope(
        client,
        current_term_only=current_term_only,
        course=course,
        allow_schedule_fetch=allow_schedule_fetch,
        pushdown_course=pushdown_course,
    )
    failed: list[str] = []
    paused: str | None = None
    if pushdown_course:
        client_course = course if isinstance(scope, term.ManualTerm) else None
    else:
        client_course = course or None
    try:
        rows = client.fetch_deadline_overview(
            course=client_course,
            horizon_days=days,
            only_courses=scope,
            errors=failed,
            refresh=refresh,
            resume=resume,
        )
    except ScanPaused as exc:
        paused, rows = str(exc), exc.rows
    if pushdown_course and course:
        kw = course.casefold()
        rows = [r for r in rows if kw in str(r["course"]).casefold()]
    return {
        "rows": rows,
        "failed": failed,
        "paused": paused,
        "scope": scope,
        "is_manual": isinstance(scope, term.ManualTerm),
    }


def query_exams(
    client,
    *,
    course: str = "",
    current_term_only: bool = False,
    require_cache: bool = False,
) -> dict:
    """查询考试列表并按本学期起始日和关键词过滤。"""
    from .client import parse_exam_rows

    kw = (course or "").strip()
    start = None
    if current_term_only:
        sc = schedule.cached_schedule()
        if sc is None:
            if require_cache:
                return {
                    "missing_cache": True,
                    "term_start": None,
                    "keyword": kw,
                    "raw": [],
                    "items": [],
                }
        else:
            start = schedule.term_start(sc)
    raw_rows = client.fetch_exams()
    parsed = parse_exam_rows(raw_rows)
    if start is not None:
        parsed = [r for r in parsed if r["start"].date() >= start]
    if kw:
        kw_cf = kw.casefold()
        parsed = [r for r in parsed if kw_cf in r["name"].casefold()]
    return {
        "missing_cache": False,
        "term_start": start,
        "keyword": kw,
        "raw": raw_rows,
        "items": parsed,
    }


def normalize_notice(item: dict) -> dict:
    """将通知中心原始条目整理为结构化字典。"""
    from .client import notice_time_str, parse_notice_attachments, strip_tags

    return {
        "title": (item.get("title") or "").strip(),
        "sender": item.get("createrName") or item.get("sender") or "",
        "time": notice_time_str(item),
        "unread": str(item.get("isread", "1")) == "0",
        "content": strip_tags(item.get("content") or ""),
        "attachments": parse_notice_attachments(item.get("attachment")),
        "image_count": len(item.get("imgs") or []),
    }


def query_notices(
    client,
    *,
    limit: int = 20,
    unread_only: bool = False,
    keyword: str = "",
    attachment_type: str = "",
) -> list[dict]:
    """查询通知中心并返回统一结构的通知列表。"""
    n = int(limit)
    if n < 1:
        raise ValueError("limit 至少为 1")
    raw = client.fetch_notices(
        limit=min(n, 100),
        unread_only=unread_only,
        keyword=keyword,
        attachment_type=attachment_type,
    )
    return [normalize_notice(it) for it in raw]


def build_daily_brief(
    client,
    *,
    offline: bool = False,
    horizon_days: int = 7,
    notice_limit: int = 5,
    now: dt.datetime | None = None,
    allow_schedule_fetch_failure: bool = False,
    abort_on_manual_hw_error: bool = False,
) -> dict:
    """聚合今日简报数据：今日课表、下节课、近期作业截止与最新通知。"""
    days = int(horizon_days)
    n_limit = int(notice_limit)
    if days < 1 or n_limit < 0:
        raise ValueError("horizon_days 至少为 1，notice_limit 不能为负")
    cur_now = now or dt.datetime.now()
    today = cur_now.date()
    sc = schedule.cached_schedule()
    manual = None
    if not offline and client is not None:
        manual = term.load(client)
        if sc is None and not manual:
            if allow_schedule_fetch_failure:
                try:
                    sc = schedule.term_schedule(client)
                except Exception:
                    sc = None
            else:
                sc = schedule.term_schedule(client)
    week = schedule.current_week(sc, today) if sc else 0
    today_rows = schedule.today_rows(sc) if sc else []
    next_hit = schedule.next_lesson(sc, cur_now) if sc else None

    hw_rows: list[dict] = []
    hw_failed: list[str] = []
    hw_error: Exception | None = None
    hw_paused: str | None = None
    hw_skipped_no_cache = False
    notices: list[dict] = []
    notice_error: Exception | None = None

    if not offline and client is not None:
        if sc is None and not manual:
            hw_skipped_no_cache = True
        else:
            only = manual or schedule.active_names(sc or {})
            try:
                hw_rows = client.fetch_deadline_overview(
                    horizon_days=days, only_courses=only, errors=hw_failed
                )
            except ScanPaused as exc:
                hw_paused = str(exc)
            except Exception as exc:
                hw_error = exc
        stop_before_notices = (
            hw_paused is not None
            or (abort_on_manual_hw_error and hw_error is not None and manual is not None)
        )
        if not stop_before_notices and n_limit > 0:
            try:
                raw_notices = client.fetch_notices(limit=min(n_limit, 50))
                notices = [normalize_notice(it) for it in raw_notices]
            except Exception as exc:
                notice_error = exc

    return {
        "now": cur_now,
        "today": today,
        "offline": bool(offline),
        "has_schedule": sc is not None,
        "manual": manual,
        "week": week,
        "today_rows": today_rows,
        "next_lesson": next_hit,
        "hw_rows": hw_rows,
        "hw_failed": hw_failed,
        "hw_error": hw_error,
        "hw_paused": hw_paused,
        "hw_skipped_no_cache": hw_skipped_no_cache,
        "notices": notices,
        "notice_error": notice_error,
    }
