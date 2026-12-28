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
import datetime as dt
import os
import sys
from pathlib import Path

from . import overview, render, schedule, term

# ---------------------------------------------------------------- 公共辅助

def _client():
    from .client import ChaoxingClient
    return ChaoxingClient()


def _stderr(msg) -> None:
    render.stderr(msg)


def _login_or_die(cli) -> None:
    r = cli.ensure_login()
    if not r.ok:
        msg = str(r.msg).replace("（请调用 login 工具或检查 config.json）",
                                 "").replace("（）", "")
        _stderr(f"登录失败：{msg}".rstrip("：: "))
        print("凭据：config.json（phone/password）或环境变量 "
              "CHAOXING_PHONE / CHAOXING_PASSWORD（与 MCP 共用）",
              file=sys.stderr)
        raise SystemExit(2)


def _load_schedule() -> dict:
    """优先读取本地课表缓存，未命中时再登录并拉取全学期课表。"""
    sc = schedule.cached_schedule()
    if sc is None:
        cli = _client()
        _login_or_die(cli)
        sc = schedule.term_schedule(cli)
    return sc


def _require_course(course: str, clazzid: str = "") -> bool:
    """纯参数校验：课程关键词与班号不能同时为空，错参数不触发网络请求。"""
    if not (course or "").strip() and not (clazzid or "").strip():
        _stderr("请提供课程名关键词（或指定 --clazzid）")
        return False
    return True


def _resolve_course(course: str, clazzid: str = ""):
    """校验参数、登录后按关键词与班号定位课程，未找到时输出提示并返回 None。"""
    if not _require_course(course, clazzid):
        return None
    cli = _client()
    _login_or_die(cli)
    c = cli.find_course(course, clazzid)
    if not c:
        hint = f"（--clazzid {clazzid} 也不匹配）" if clazzid else ""
        _stderr(f"未找到包含「{course}」的课程{hint}")
        return None
    return cli, c


# ---------------------------------------------------------------- 命令

def cmd_login(a) -> int:
    """显式登录并持久化会话 cookie。"""
    cli = _client()
    try:
        r = cli.login(a.phone or None, a.password or None)
    except Exception as e:
        if a.json:
            render.print_json({"ok": False, "msg": str(e)})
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
        render.print_json({"ok": bool(r.ok), "msg": r.msg, "name": name or None})
        return 0 if r.ok else 2
    if r.ok:
        who = f"（{name}）" if name else ""
        print(render.c(f"登录成功{who}：{r.msg}", "green"))
        return 0
    _stderr(f"登录失败：{r.msg}")
    return 2


def cmd_refresh(a) -> int:
    """强制重新拉取全学期课表并写入本地 store.json 缓存。"""
    cli = _client()
    _login_or_die(cli)
    cli._sched_full_cache = None
    cli._sched_full_cache_at = 0.0
    sc = cli.fetch_schedule_full()
    if not (sc.get("lessons") or []):
        msg = "服务端返回空课表，为保护已有本地缓存未覆写 store.json"
        if a.json:
            render.print_json({"ok": False, "msg": msg, "lessons": 0})
            return 1
        _stderr(msg)
        return 1
    store = schedule.save_schedule_cache(sc)
    week = schedule.current_week(sc, dt.date.today())
    ts = schedule.term_start(sc)
    info = {
        "ok": True,
        "saved_at": sc["saved_at"],
        "lessons": len(sc.get("lessons") or []),
        "week": week,
        "term_start": f"{ts:%Y-%m-%d}" if ts else None,
        "store": str(store),
    }
    if a.json:
        render.print_json(info)
        return 0
    print(render.c("课表缓存已刷新 ✓", "green"),
          render.c(f"{info['lessons']} 节课 · 第 {week} 周 · {store}", "dim"))
    return 0


def cmd_whoami(a) -> int:
    cli = _client()
    _login_or_die(cli)
    p = cli.fetch_profile()
    if a.json:
        render.print_json({"name": p.get("name"), "studentId": p.get("studentId") or "",
                           "school": p.get("school"), "uid": p.get("uid"),
                           "fid": p.get("fid"), "schoolYear": p.get("schoolYear"),
                           "semester": p.get("semester")})
        return 0
    print(render.row(["姓名", p.get("name", "?")], [8, 40]))
    if p.get("studentId"):
        print(render.row(["学号", p.get("studentId")], [8, 40]))
    print(render.row(["学校", p.get("school", "?")], [8, 40]))
    print(render.row(["uid", p.get("uid", "?")], [8, 40]))
    if p.get("fid"):
        print(render.row(["fid", p.get("fid")], [8, 40]))
    if p.get("schoolYear"):
        print(render.row(["学期", f"{p['schoolYear']} 第 {p.get('semester', '?')} 学期"], [8, 40]))
    return 0


def cmd_status(a) -> int:
    """本机状态一览：默认零网络，检查缓存年龄、凭据配置与学期锚点。"""
    info = overview.local_status()
    if a.probe:
        cli = _client()
        r = cli.ensure_login()
        info["login_ok"] = bool(r.ok)
        if r.ok:
            p = cli.fetch_profile()
            info["name"] = p.get("name")
    if a.json:
        render.print_json(info)
        return 0
    for line in render.status_lines(info):
        print(line)
    return 0


def cmd_term(a) -> int:
    """管理本账号的本学期手选名单。"""
    cli = _client()
    _login_or_die(cli)
    result = term.manage(cli, a.action, getattr(a, "indices", None))
    if a.json:
        render.print_json(result)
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
    sc = schedule.cached_schedule()
    manual = term.load(cli)
    names = schedule.active_names(sc) if sc is not None else set()
    rows = cli.fetch_courses()

    def active(c):
        return term.key(c) in manual.keys if manual else c["name"] in names

    if a.json:
        render.print_json([
            {"name": c["name"], "teacher": c.get("teacher") or "",
             "courseid": c["courseid"], "clazzid": c["clazzid"],
             "active": active(c)}
            for c in rows])
        return 0
    for line in render.courses_lines(rows, active, is_manual=bool(manual), has_schedule=sc is not None):
        print(line)
    return 0


def cmd_today(a) -> int:
    sc = _load_schedule()
    today = dt.date.today()
    week = schedule.current_week(sc, today)
    rows = schedule.today_rows(sc)
    now = dt.datetime.now()
    if a.json:
        render.print_json([
            {"start": render.jdt(s), "end": render.jdt(e), "name": name,
             "location": loc, "teacher": tea,
             "state": schedule.lesson_state(s, e, now)}
            for _, s, e, name, loc, tea in rows])
        return 0
    for line in render.today_lines(rows, today, week, now):
        print(line)
    return 0


def cmd_next(a) -> int:
    sc = _load_schedule()
    now = dt.datetime.now()
    hit = schedule.next_lesson(sc, now)
    if a.json:
        if not hit:
            render.print_json(None)
            return 0
        off, s, e, name, loc, tea = hit
        render.print_json({"name": name, "start": render.jdt(s), "end": render.jdt(e),
                           "location": loc, "teacher": tea, "daysAhead": off,
                           "minutesLeft": int((s - now).total_seconds() // 60)})
        return 0
    for line in render.next_lesson_lines(hit, now):
        print(line)
    return 0


def cmd_week(a) -> int:
    # 参数校验先于登录探测与缓存读取，错周次不触发网络请求
    if a.week is not None and a.week < 1:
        _stderr("周数从 1 开始")
        return 1
    sc = _load_schedule()
    cur = sc.get("curriculum", {})
    today = dt.date.today()
    cur_week = schedule.current_week(sc, today) or 1
    week = a.week or cur_week
    maxw = int(cur.get("maxWeek") or 0)
    if maxw and a.week is not None and a.week > maxw:
        _stderr(f"这个学期只有 {maxw} 周（当前第 {cur_week} 周）")
        return 1
    monday, rows = schedule.week_rows(sc, week, ref_date=today)
    if a.json:
        render.print_json([
            {"date": f"{s:%Y-%m-%d}", "start": f"{s:%H:%M}", "end": f"{e:%H:%M}",
             "name": name, "location": loc, "teacher": tea}
            for _, s, e, name, loc, tea in rows])
        return 0
    if a.grid:
        from .weekgrid import render_week_grid
        print(render_week_grid(rows, week=week, monday=monday,
                               today=today, color=render.c,
                               width=None, header_rule=True))
        return 0
    for line in render.week_lines(rows, week, monday, today):
        print(line)
    return 0


def cmd_hw(a) -> int:
    if a.course is not None and not a.course.strip():
        _stderr("--course 关键词不能为空")
        return 1
    days = getattr(a, "days", 90)
    if days < 1:
        _stderr("--days 至少为 1")
        return 1
    cli = _client()
    _login_or_die(cli)
    try:
        res = overview.query_homework_deadlines(
            cli,
            course=a.course or "",
            horizon_days=days,
            current_term_only=not a.all_courses,
            refresh=a.refresh,
            resume=a.resume,
            allow_schedule_fetch=True,
            pushdown_course=True,
        )
    except ValueError as exc:
        _stderr(str(exc))
        return 1
    rows, failed, paused = res["rows"], res["failed"], res["paused"]
    if paused:
        _stderr(paused)
    if failed:
        _stderr("⚠ 这些课的作业没拉到（可能未开放作业功能）："
                + "、".join(render.clip(n, 18) for n in failed[:6])
                + (f" 等 {len(failed)} 门" if len(failed) > 6 else ""))
    if a.json:
        items = [
            {"course": r["course"], "title": r["title"], "status": r["status"],
             "deadline": render.jdt(r.get("deadline_dt")) or r.get("deadline"),
             "url": r.get("url") or ""}
            for r in rows]
        render.print_json({"stopped": paused, "complete": False, "items": items} if paused else items)
        return 3 if paused else 0
    if not rows:
        if paused or failed:
            return 3 if paused else 1
        what = f"「{a.course}」" if a.course else ""
        print(render.c(f"没有待交的作业 {what}✓", "green"))
        return 0
    for line in render.hw_deadlines_lines(rows, dt.datetime.now()):
        print(line)
    return 3 if paused else 0


def cmd_hw_grades(a) -> int:
    """查看单门课已公布的作业分数与本页得分率。"""
    from .grades import GradeError, GradePaused, overview as grades_overview
    if not _require_course(a.course, a.clazzid):
        return 1
    if a.offset < 0 or not 1 <= a.limit <= 30:
        _stderr("offset 必须非负，limit 须为 1 到 30")
        return 1
    cli = _client()
    _login_or_die(cli)
    try:
        result = grades_overview(cli, a.course, a.clazzid, a.offset, a.limit)
    except GradeError as exc:
        _stderr(str(exc))
        return 3 if (isinstance(exc, GradePaused) or "9010" in str(exc)) else 1
    except Exception as exc:
        _stderr("读取作业成绩失败，请核对网络和登录状态。")
        return 3 if "9010" in str(exc) else 1
    if a.json:
        render.print_json(result)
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
    resolved = _resolve_course(a.course, a.clazzid)
    if resolved is None:
        return 1
    cli, c = resolved
    try:
        data = cli.fetch_homework(c)
    except RuntimeError as e:
        if "workEnc" in str(e) and a.clazzid:
            others = [str(x["clazzid"]) for x in cli.fetch_courses()
                      if x["name"] == c["name"]
                      and str(x["clazzid"]) != a.clazzid]
            hint = f"；同名班还有：{'、'.join(others)}" if others else ""
            _stderr(f"班 {a.clazzid} 未生成作业签名（可能未开放作业功能）{hint}")
            return 1
        raise
    items = data.get("items") or []
    if a.json:
        prog = data.get("progress")
        render.print_json({
            "course": c["name"],
            "progress": {"done": prog[0], "total": prog[1]} if prog else None,
            "items": [{"index": it["index"], "title": it["title"],
                       "status": it["status"] or "", "url": it["url"] or ""}
                      for it in items]})
        return 0
    head = f"作业 {len(items)} 份"
    if data.get("progress"):
        head += f"（进度 {data['progress'][0]}/{data['progress'][1]}）"
    print(render.c(c["name"], "bold"), render.c(head, "cyan"))
    if not items:
        print(render.c("（没有作业）", "dim"))
        return 0
    for line in render.hw_ls_lines(data):
        print(line)
    print(render.c("\n详情：xxt hw-info 课程名 序号", "dim"))
    return 0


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
        render.print_json(result)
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
    if a.index < 1:
        _stderr("序号从 1 开始")
        return 1
    resolved = _resolve_course(a.course, a.clazzid)
    if resolved is None:
        return 1
    cli, c = resolved
    try:
        d = cli.fetch_homework_detail(c, a.index)
    except IndexError as e:
        _stderr(str(e))
        return 1
    if a.json:
        render.print_json({
            "course": c["name"], "index": d["index"], "status": d["status"],
            "title": d.get("title"), "questionCount": d.get("question_count"),
            "fullScore": d.get("full_score"), "startTime": d.get("start_time"),
            "deadline": d.get("deadline"), "score": d.get("score")})
        return 0
    print(render.c(c["name"], "bold"), render.c(f"第 {d['index']} 份作业", "cyan"))
    for line in render.hw_info_lines(d):
        print(line)
    return 0


def cmd_exam(a) -> int:
    cli = _client()
    _login_or_die(cli)
    res = overview.query_exams(
        cli,
        course=getattr(a, "course", "") or "",
        current_term_only=not a.all,
        require_cache=False,
    )
    rows = res["items"]
    start = res["term_start"]
    if a.json:
        render.print_json([
            {"name": r["name"], "start": render.jdt(r["start"]), "end": render.jdt(r["end"]),
             "durationMin": r["durationMin"], "status": r["status"],
             "answer": r["answer"], "score": r["score"], "mode": r["mode"]}
            for r in rows])
        return 0
    for line in render.exam_lines(rows, start, bool(a.all), dt.datetime.now()):
        print(line)
    return 0


def cmd_notice(a) -> int:
    if a.limit < 1:
        _stderr("--limit 至少为 1")
        return 1
    att_type = (getattr(a, "type", "") or "").strip()
    cli = _client()
    _login_or_die(cli)
    items = overview.query_notices(
        cli,
        limit=a.limit,
        unread_only=a.unread,
        keyword=a.kw or "",
        attachment_type=att_type,
    )
    if a.json:
        render.print_json([
            {"title": it["title"],
             "sender": it["sender"],
             "time": it["time"],
             "unread": it["unread"],
             "content": it["content"],
             "attachments": it["attachments"]}
            for it in items])
        return 0
    if not items:
        what = "未读" if a.unread else ""
        if a.kw:
            what += f"含「{a.kw}」的"
        if att_type:
            what += f"类型 {att_type} "
        print(render.c(f"没有{what}通知", "green"))
        return 0
    for line in render.notice_lines(items, full=bool(a.full)):
        print(line)
    return 0


def cmd_progress(a) -> int:
    cli = _client()
    _login_or_die(cli)
    res = overview.query_progress_overview(
        cli,
        current_term_only=not a.all_courses,
        allow_schedule_fetch=True,
        include_completed=bool(getattr(a, "all", False)),
    )
    failed = res["failed"]
    if failed:
        _stderr("⚠ 以下课程进度未拉到："
                + "、".join(render.clip(r["course"], 18) for r in failed[:6])
                + (f" 等 {len(failed)} 门" if len(failed) > 6 else ""))
    todo = res["items"]
    if a.json:
        render.print_json([
            {"course": r["course"], "done": r.get("done") or 0, "total": r.get("total") or 0,
             "left": max(0, (r.get("total") or 0) - (r.get("done") or 0))}
            for r in todo])
        return 0
    if not todo:
        if failed and res["ok_count"] == 0:
            print(render.c("未能获取任何课程的任务点进度（请检查网络或上方失败列表）", "yellow"))
            return 1
        if failed:
            print(render.c("其余课程任务点已完成（部分课程拉取失败，见上方告警）", "yellow"))
            return 0
        print(render.c("任务点全部完成 ✓", "green"))
        return 0
    for line in render.progress_lines(todo):
        print(line)
    return 0


def cmd_materials(a) -> int:
    clazzid = getattr(a, "clazzid", "")
    if not _require_course(a.course, clazzid):
        return 1
    if a.depth < 1:
        _stderr("--depth 至少为 1")
        return 1
    resolved = _resolve_course(a.course, clazzid)
    if resolved is None:
        return 1
    cli, c = resolved
    folder = getattr(a, "folder", 0) or 0
    enc = getattr(a, "enc", "") or ""
    if a.find:
        items = cli.fetch_materials_recursive(c, a.find, max_depth=a.depth)
    else:
        items = cli.fetch_materials(c, folder_data_id=folder, folder_enc=enc)
    if a.json:
        render.print_json(items)
        return 0
    if not items:
        print(render.c("（空）", "dim"))
        return 0
    for it in items:
        kind = it.get("type", "")
        idtag = render.c(f"[{it.get('data_id')}]", "dim")
        icon = render.c("📁", "cyan") if kind == "afolder" else "📄"
        label = it.get("path") or it.get("name") or "?"
        enc_hint = f"  enc={it['enc']}" if kind == "afolder" and it.get("enc") else ""
        print(f"{icon} {label}  {idtag}{render.c(enc_hint, 'dim')}")
    print(render.c("\n下载：xxt download 课程名 --id 编号（或 --find 关键词）",
                   "dim"))
    return 0


def cmd_chapters(a) -> int:
    """章节任务点明细，查看尚未完成的小节。"""
    resolved = _resolve_course(a.course, getattr(a, "clazzid", ""))
    if resolved is None:
        return 1
    cli, c = resolved
    data = cli.fetch_chapters(c)
    prog = data.get("progress")
    nodes = data.get("nodes") or []
    if a.json:
        render.print_json({
            "course": c["name"],
            "progress": {"done": prog[0], "total": prog[1]} if prog else None,
            "nodes": [{"level": lvl, "text": t} for lvl, t in nodes],
        })
        return 0
    for line in render.chapters_lines(c["name"], prog, nodes, todo_only=bool(a.todo)):
        print(line)
    return 0


def _try_download(cli, c: dict, data_id: int, save: str, name: str,
                  code: str = ""):
    """下载资料，遇 9010 反爬拦截时引导人工验证码并在未解除时抛出异常。"""
    try:
        return cli.download_material(c, data_id, save, name)
    except RuntimeError as e:
        if "9010" not in str(e):
            raise
    cap = str(Path.home() / ".xxt_captcha.png")
    if not code:
        if not cli.fetch_antispider_captcha(cap):
            raise RuntimeError("9010 反爬拦截，且取验证码图片失败，稍后再试")
        try:
            if sys.stdin.isatty():
                print(render.c(f"触发学习通反爬拦截，验证码已存 {cap}（打开看图）",
                               "yellow"))
                for _ in range(3):
                    code = input("输入图中 4 位验证码（回车放弃）: ").strip()
                    if not code or len(code) == 4:
                        break
        except EOFError:
            code = ""
        if len(code) != 4:
            raise RuntimeError(
                f"9010 反爬拦截未解除。验证码图片已存：{cap}\n"
                "打开图片识读后重跑，加 --code 四位码 参数提交")
    if not cli.submit_antispider_captcha(code):
        cli.fetch_antispider_captcha(cap)
        raise RuntimeError(
            "9010 验证码不对或已跨会话失效（验证码与取图会话绑定）。"
            f"最稳路径：在本机终端直接跑 xxt download（交互输入验证码）。"
            f"已换新图：{cap}")
    return cli.download_material(c, data_id, save, name)


def cmd_download(a) -> int:
    clazzid = getattr(a, "clazzid", "")
    if not _require_course(a.course, clazzid):
        return 1
    if not a.id and not a.find:
        _stderr("要 --id 编号或 --find 关键词（先 xxt materials 看看）")
        return 1
    resolved = _resolve_course(a.course, clazzid)
    if resolved is None:
        return 1
    cli, c = resolved
    hit = None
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
    print(render.c(f"已下载：{out['path']}（{out['size'] // 1024} KB）", "green"))
    return 0


def cmd_active(a) -> int:
    """课程课堂活动列表。"""
    resolved = _resolve_course(a.course, a.clazzid)
    if resolved is None:
        return 1
    cli, c = resolved
    items = cli.fetch_activities(c)
    if a.ongoing:
        items = [it for it in items if it["status_code"] == 1]
    if a.json:
        render.print_json({"course": c["name"], "clazzid": c["clazzid"], "items": items})
        return 0
    for line in render.activities_lines(c["name"], items, ongoing_only=bool(a.ongoing)):
        print(line)
    return 0


def cmd_course_notice(a) -> int:
    """课程公告与课程详情弹窗内容。"""
    resolved = _resolve_course(a.course, a.clazzid)
    if resolved is None:
        return 1
    cli, c = resolved
    items = cli.fetch_course_notices(c)
    if a.json:
        render.print_json({"course": c["name"], "clazzid": c["clazzid"], "items": items})
        return 0
    print(render.c(c["name"], "bold"), render.c(f"课程公告/信息（{len(items)} 项）", "cyan"))
    if not items:
        print(render.c("（暂无课程公告）", "dim"))
        return 0
    for it in items:
        print(render.c(f"■ {it['label']}", "yellow"))
        print(f"  {it['content']}")
    return 0


def cmd_wrong(a) -> int:
    """课程错题集查询。"""
    resolved = _resolve_course(a.course, a.clazzid)
    if resolved is None:
        return 1
    cli, c = resolved
    items = cli.fetch_wrong_questions(c, keyword=a.kw or "", qtype=a.type or "")
    if a.json:
        render.print_json({"course": c["name"], "clazzid": c["clazzid"], "items": items})
        return 0
    print(render.c(c["name"], "bold"), render.c(f"错题集（{len(items)} 题）", "cyan"))
    if not items:
        print(render.c("（暂无错题）", "green"))
        return 0
    for q in items:
        tag = f"[{q['type']}] " if q.get("type") else ""
        print(f"{q['index']}. {tag}{q['stem']}")
        for opt in q.get("options") or []:
            print(f"   {opt}")
        if q.get("answer"):
            print(render.c(f"   参考：{q['answer']}", "dim"))
    return 0


def cmd_pan_dl(a) -> int:
    """下载个人云盘单个文件。"""
    if not (a.file_id or "").strip():
        _stderr("请提供云盘文件 id（先运行 xxt pan 查看）")
        return 1
    cli = _client()
    _login_or_die(cli)
    save = str(Path(a.dir).resolve())
    out = cli.download_pan_file(a.file_id, save, folder_id=a.folder or "", filename=a.name or "")
    if a.json:
        render.print_json(out)
        return 0
    print(render.c(f"已下载：{out['path']}（{out['size'] // 1024} KB）", "green"))
    return 0


def cmd_digest(a) -> int:
    """每日简报：汇总今日课表、下一节课、近期截止作业与最新通知。"""
    if a.days < 1 or a.notices < 0:
        _stderr("--days 至少为 1，--notices 不能为负")
        return 1
    cli = None
    if not a.offline:
        cli = _client()
        _login_or_die(cli)
    brief = overview.build_daily_brief(
        cli,
        offline=bool(a.offline),
        horizon_days=a.days,
        notice_limit=a.notices,
        abort_on_manual_hw_error=True,
    )
    if brief["hw_paused"]:
        _stderr(brief["hw_paused"])
        if a.json:
            render.print_json({"stopped": brief["hw_paused"], "complete": False})
        return 3
    if brief["hw_error"] is not None:
        _stderr(f"⚠ 作业截止拉取失败：{brief['hw_error']}")
        if brief["manual"]:
            return 1
    if brief["notice_error"] is not None:
        _stderr(f"⚠ 通知拉取失败：{brief['notice_error']}")
    if a.json:
        render.print_json(render.digest_json(brief))
        return 0
    if not a.offline and brief["hw_failed"]:
        _stderr("⚠ 未拉到作业：" + "、".join(render.clip(n, 18) for n in brief["hw_failed"][:6]))
    for line in render.digest_lines(brief, days=a.days, notice_limit=a.notices):
        print(line)
    return 0


def cmd_pan(a) -> int:
    cli = _client()
    _login_or_die(cli)
    d = cli.fetch_pan_files(a.folder)
    if a.json:
        render.print_json(d)
        return 0
    rows = d.get("items") if isinstance(d, dict) else d
    where = d.get("where", "?") if isinstance(d, dict) else "?"
    print(render.c(f"{where}（{len(rows or [])} 项）", "dim"))
    for f in rows or []:
        kind = f.get("kind") or f.get("type") or ""
        size = f"  {render.pad(f.get('size') or '-', 8)}" if kind != "folder" else ""
        print(f"{'📁' if kind == 'folder' else '📄'} "
              f"{f.get('name') or f.get('title')}{size}  "
              + render.c(f"[{f.get('id', '')}]", "dim"))
    if any((f.get("kind") == "folder" for f in rows or [])):
        print(render.c("下钻：xxt pan 文件夹id", "dim"))
    return 0


def cmd_ics(a) -> int:
    # 直接用 client.build_ics 与课表缓存，命中缓存时省去登录探测与逐周拉取
    from .client import build_ics
    sc = _load_schedule()
    ics = build_ics(sc.get("lessons", []), sc.get("curriculum", {}),
                    cal_name=f"课表-{sc.get('curriculum', {}).get('schoolYear', '')}")
    path = Path(a.output).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(ics, encoding="utf-8", newline="")
    print(render.c(f"已导出：{path}（{ics.count('BEGIN:VEVENT')} 节课，"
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
    render.setup_console()
    args = build_parser().parse_args(argv)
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
        print(render.c(f"出错了：{e}", "red"), file=sys.stderr)
        return 3 if "9010" in str(e) else 1


if __name__ == "__main__":
    raise SystemExit(main())
