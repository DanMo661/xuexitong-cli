# -*- coding: utf-8 -*-
"""CLI 与 client 侧纯逻辑单元测试（零网络依赖）。

直接运行：  python tests/test_cli.py
"""
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _fake_sc(first_monday, lessons):
    """合成全学期课表缓存：firstWeekDate 用本地 04:00 的 ms 保证 ms_to_date 落回同一天。"""
    from xuexitong_mcp.client import ms_to_date
    ms = int(datetime(first_monday.year, first_monday.month,
                      first_monday.day, 4, 0).timestamp() * 1000)
    assert ms_to_date(ms) == first_monday
    return {
        "saved_at": "2026-10-27T10:00:00",
        "lessons": lessons,
        "curriculum": {
            "firstWeekDate": ms, "maxWeek": 20,
            "lessonTimeConfigArray": ["8:00-8:50", "9:00-9:50",
                                      "10:10-11:00", "14:00-14:50"],
        },
    }


def _lesson(name, dow, begin, length, weeks):
    return {"name": name, "dayOfWeek": dow, "beginNumber": begin,
            "length": length, "weeks": weeks, "location": "教三",
            "teacherName": "张三"}


def test_cli_helpers_and_parser():
    """验证渲染宽度原语与 CLI 子命令解析器装配。"""
    from xuexitong_mcp import cli, render
    assert render.w("数字信号处理") == 12
    assert render.w("HW1") == 3
    assert render.pad("ab", 5) == "ab   "
    assert render.w(render.clip("数字信号处理_DSP", 10)) <= 10
    assert render.clip("abc", 10) == "abc"
    p = cli.build_parser()
    a = p.parse_args(["today"])
    assert a.fn is cli.cmd_today
    a = p.parse_args(["materials", "数图", "--find", "实验"])
    assert a.course == "数图" and a.find == "实验"
    a = p.parse_args(["exam", "--all"])
    assert a.all is True


def test_client_exam_rows_parse():
    from xuexitong_mcp.client import parse_exam_rows
    rows = parse_exam_rows([
        ["", "图论试卷", "2026-12-19 09:00 至 2026-12-30 22:00",
         "180", "未开始", "未交", "---", "未设置终端", ""],
        ["", "坏行", "时间乱写", "60", "", "", "", ""],
    ])
    assert len(rows) == 1
    r = rows[0]
    assert r["name"] == "图论试卷" and r["durationMin"] == "180"
    assert f"{r['start']:%Y-%m-%d %H:%M}" == "2026-12-19 09:00"


def test_cli_next_lesson_same_day_and_next_week():
    from xuexitong_mcp import schedule
    fw = datetime(2026, 9, 7).date()
    sc = _fake_sc(fw, [
        _lesson("信号", 1, 1, 2, "1-20"),
        _lesson("物理", 1, 4, 1, "1-20"),
        _lesson("毛概", 5, 1, 2, "1-20"),
    ])
    now = datetime(2026, 10, 26, 7, 0)
    hit = schedule.next_lesson(sc, now)
    assert hit and hit[0] == 0 and hit[3] == "信号"
    assert hit[1] == datetime(2026, 10, 26, 8, 0)
    hit = schedule.next_lesson(sc, datetime(2026, 10, 26, 12, 0))
    assert hit and hit[0] == 0 and hit[3] == "物理"
    hit = schedule.next_lesson(sc, datetime(2026, 10, 30, 9, 30))
    assert hit and hit[0] == 3 and hit[3] == "信号"
    assert hit[1] == datetime(2026, 11, 2, 8, 0)


def test_cli_next_lesson_weeks_filter_and_none():
    from xuexitong_mcp import schedule
    fw = datetime(2026, 9, 7).date()
    sc = _fake_sc(fw, [_lesson("单周课", 1, 1, 2, "2")])
    assert schedule.next_lesson(sc, datetime(2026, 10, 26, 7, 0)) is None
    hit = schedule.next_lesson(sc, datetime(2026, 9, 14, 7, 0))
    assert hit and hit[3] == "单周课" and hit[0] == 0
    sc2 = _fake_sc(fw, [_lesson("双段课", 1, 1, 1, "2,10")])
    hit = schedule.next_lesson(sc2, datetime(2026, 10, 26, 7, 0))
    assert hit and hit[3] == "双段课" and hit[0] == 14
    assert hit[1].date() == datetime(2026, 11, 9).date()
    sc3 = _fake_sc(fw, [_lesson("超界课", 3, 1, 1, "10")])
    assert schedule.next_lesson(sc3, datetime(2026, 10, 26, 7, 0)) is None


def test_cli_fmt_countdown():
    from xuexitong_mcp import schedule
    assert schedule.fmt_countdown(45) == "45 分钟"
    assert schedule.fmt_countdown(60) == "1 小时"
    assert schedule.fmt_countdown(89) == "1 小时 29 分"
    assert schedule.fmt_countdown(1440) == "1 天"
    assert schedule.fmt_countdown(1500) == "1 天 1 小时"


def test_cli_today_rows_zero_network_shape():
    from xuexitong_mcp import schedule
    fw = datetime(2026, 9, 7).date()
    sc = _fake_sc(fw, [
        _lesson("信号", 2, 1, 2, "1-20"),
        _lesson("无周串", 2, 4, 1, ""),
    ])
    rows = schedule.today_rows(sc)
    assert all(r[1] <= r[2] for r in rows)


def test_cli_hw_ls_lines_render():
    """验证 hw-ls 表格渲染的序号、截断标题与状态列对齐。"""
    from xuexitong_mcp import render
    old = render._COLOR
    render._COLOR = False
    try:
        data = {"progress": (3, 5), "items": [
            {"index": 1, "title": "实验一 信号采样", "status": "已完成", "url": ""},
            {"index": 2, "title": "实验二 频谱分析", "status": "未提交", "url": ""},
            {"index": 3, "title": "实验三 滤波器设计", "status": "", "url": ""},
            {"index": 4, "title": "超长作业标题" * 20, "status": "待批阅", "url": ""},
        ]}
        lines = render.hw_ls_lines(data)
        assert len(lines) == 5 and lines[0].startswith("序号")
        assert lines[1].startswith("1") and "实验一 信号采样" in lines[1]
        assert "已完成" in lines[1]
        assert lines[2].startswith("2") and "未提交" in lines[2]
        assert "未知" in lines[3]
        assert "…" in lines[4] and "待批阅" in lines[4]
        for ln, st in ((lines[1], "已完成"), (lines[2], "未提交")):
            assert render.w(ln[:ln.index(st)]) == \
                render.w(lines[0][:lines[0].index("状态")])
        assert len(render.hw_ls_lines({"progress": None, "items": []})) == 1
    finally:
        render._COLOR = old


def test_cli_hw_status_style():
    from xuexitong_mcp import render
    assert render.hw_status_style("已完成") == ("已完成", "green")
    assert render.hw_status_style("待批阅") == ("待批阅", "green")
    assert render.hw_status_style("未提交") == ("未提交", "yellow")
    assert render.hw_status_style("已截止") == ("已截止", "red")
    assert render.hw_status_style("") == ("未知", "gray")
    assert render.hw_status_style(None) == ("未知", "gray")


def test_cli_hw_info_lines():
    """验证 hw-info 键值渲染对缺失字段与单边时间的处理。"""
    from xuexitong_mcp import render
    old = render._COLOR
    render._COLOR = False
    try:
        d = {"index": 2, "status": "已完成", "title": "实验4 整体调试实验报告",
             "question_count": 1, "full_score": 100,
             "start_time": "06-21 18:51", "deadline": "07-01 18:51",
             "score": "68"}
        lines = render.hw_info_lines(d)
        join = "\n".join(lines)
        assert len(lines) == 6
        assert "实验4 整体调试实验报告" in join
        assert "06-21 18:51 至 07-01 18:51" in join
        assert "100" in join and "68" in join and "已完成" in join
        empty = render.hw_info_lines({"index": 1, "status": ""})
        j2 = "\n".join(empty)
        assert "—" in j2 and " 至 " not in j2 and "未知" in j2
        one = render.hw_info_lines({"start_time": "06-21 18:51"})
        j3 = "\n".join(one)
        assert "06-21 18:51" in j3 and " 至 " not in j3
    finally:
        render._COLOR = old


def test_cli_parser_hw_ls_and_hw_info():
    from xuexitong_mcp import cli as xxt
    p = xxt.build_parser()
    a = p.parse_args(["hw-ls", "数字信号处理"])
    assert a.fn is xxt.cmd_hw_ls
    assert a.course == "数字信号处理" and not a.json
    a = p.parse_args(["hw-info", "数字信号处理", "3", "--json"])
    assert a.fn is xxt.cmd_hw_info
    assert a.course == "数字信号处理" and a.index == 3 and a.json is True


def test_cli_parser_json_registered_everywhere():
    """回归：各查询子命令均注册 --json。"""
    from xuexitong_mcp import cli as xxt
    p = xxt.build_parser()
    for argv in [["login", "--json"], ["refresh", "--json"],
                 ["digest", "--json"], ["courses", "--json"],
                 ["whoami", "--json"], ["status", "--json"],
                 ["today", "--json"], ["next", "--json"],
                 ["week", "1", "--json"], ["hw", "--days", "7", "--json"],
                 ["hw-ls", "x", "--json"], ["hw-info", "x", "1", "--json"],
                 ["hw-questions", "x", "1", "--json"],
                 ["hw-grades", "x", "--json"],
                 ["active", "x", "--ongoing", "--json"],
                 ["course-notice", "x", "--clazzid", "123", "--json"],
                 ["wrong", "x", "--kw", "信号", "--json"],
                 ["exam", "--course", "数", "--json"],
                 ["notice", "--type", "work", "--json"],
                 ["progress", "--all", "--json"],
                 ["chapters", "x", "--clazzid", "123", "--json"],
                 ["materials", "x", "--clazzid", "123", "--folder", "9", "--json"],
                 ["pan", "--json"],
                 ["pan-dl", "42", "--folder", "9", "-o", "a.pdf", "--json"]]:
        a = p.parse_args(argv)
        assert a.json is True, argv
    a = p.parse_args(["download", "x", "--clazzid", "123", "--find", "a", "-o", "b.pdf"])
    assert a.clazzid == "123" and a.name == "b.pdf"
    a = p.parse_args(["week", "2", "--grid"])
    assert a.grid is True and a.week == 2
    a = p.parse_args(["notice", "--kw", "考试"])
    assert a.kw == "考试"
    a = p.parse_args(["hw", "--course", "数图"])
    assert a.course == "数图"


def test_cli_notice_time_normalize():
    from xuexitong_mcp.client import notice_time_str
    assert notice_time_str({"sendTime": "2026-10-22 16:47:26"}) == \
        "2026-10-22 16:47"
    ms = 1761228446000
    for v in (ms, str(ms)):
        out = notice_time_str({"sendTime": v})
        assert len(out) == 16 and out[4] == "-" and out[10] == " ", v
    assert notice_time_str({}) == ""


def test_cli_weekgrid_module_pure():
    """weekgrid 契约：color=None 纯文本、CJK 列对齐、空态。"""
    from xuexitong_mcp.weekgrid import render_week_grid
    rows = [(1, datetime(2026, 10, 26, 8, 0), datetime(2026, 10, 26, 9, 50),
             "数字信号处理", "教三楼405", "张三")]
    text = render_week_grid(rows, week=9,
                            monday=datetime(2026, 10, 26).date(),
                            today=datetime(2026, 10, 26).date(), color=None)
    assert "\x1b[" not in text
    assert "数字信号" in text and "…" in text
    assert "08:00" in text
    assert render_week_grid([], color=None)


def test_cross_year_homework_deadline():
    """跨年作业：作答时间含 YYYY-MM-DD HH:MM 能正确解析与排序。"""
    from datetime import date
    from xuexitong_mcp.client import nearest_datetime_for, parse_homework_detail
    html = "<p>作业详情 期末大作业 题量：3 满分：100 作答时间: 12-21 09:40 至 2027-01-04 23:59 未提交</p>"
    d = parse_homework_detail(html)
    assert d["start_time"] == "12-21 09:40"
    assert d["deadline"] == "2027-01-04 23:59"
    dt_full = nearest_datetime_for(d["deadline"], date(2026, 12, 24))
    assert dt_full == datetime(2027, 1, 4, 23, 59)


def test_parse_activities_and_notice_attachments():
    import json
    from xuexitong_mcp.client import (
        notice_time_str, parse_activities, parse_notice_attachments)
    acts = parse_activities({
        "result": 1,
        "data": {"activeList": [
            {"id": 1001, "activeType": 2, "otherId": "4", "nameOne": "位置签到",
             "status": 1, "userStatus": 0, "attendNum": 42, "releaseNum": 60,
             "startTime": 1764212460000, "nameFour": "11-27 11:01"},
            {"id": 1002, "activeType": 42, "nameOne": "随堂测1",
             "status": 2, "userStatus": 1, "attendNum": 58, "nameFour": "11-20 10:00"},
        ]},
    })
    assert len(acts) == 2
    assert acts[0]["type_name"] == "位置签到" and acts[0]["status"] == "进行中"
    assert acts[0]["participated"] is False and acts[0]["attend_num"] == 42
    assert acts[1]["type_name"] == "随堂测验" and acts[1]["participated"] is True

    raw_att = json.dumps([{"attachmentType": 25, "att_web": {
        "examOrWork": "work", "examOrWorkId": 99, "courseId": 11,
        "clazzId": 22, "title": "<b>实验五</b>"}}])
    atts = parse_notice_attachments(raw_att)
    assert atts == [{"kind": "work", "title": "实验五",
                     "course_id": "11", "clazz_id": "22", "target_id": "99"}]
    assert notice_time_str({"completeTime": "2026-12-20 08:30:11"}) == "2026-12-20 08:30"


def test_progress_all_failed_not_false_done():
    """回归：所有课程拉取失败时 cmd_progress 不得误报任务点全部完成。"""
    import io
    from contextlib import redirect_stderr, redirect_stdout
    from unittest.mock import Mock, patch
    from xuexitong_mcp import cli as xxt
    fake = Mock()
    fake.ensure_login.return_value = Mock(ok=True, msg="ok")
    fake.fetch_progress_overview.return_value = [
        {"course": "课A", "done": None, "total": None, "error": "网络超时"},
    ]
    args = xxt.build_parser().parse_args(["progress", "--all-courses"])
    out, err = io.StringIO(), io.StringIO()
    with patch.object(xxt, "_client", return_value=fake), \
         redirect_stdout(out), redirect_stderr(err):
        rc = xxt.cmd_progress(args)
    assert rc == 1
    assert "全部完成" not in out.getvalue()
    assert "课A" in err.getvalue()


def test_mcp_new_tools_and_unread_fix():
    """验证新增 MCP 工具与未读通知 '0' 标记修复、截止看板失败透传。"""
    from unittest.mock import Mock, patch
    from xuexitong_mcp import server
    fake = Mock()
    fake.ensure_login.return_value = Mock(ok=True, msg="ok")
    fake.find_course.return_value = {"name": "数字信号", "courseid": "1", "clazzid": "9", "cpi": "2"}
    fake.fetch_activities.return_value = [
        {"id": "1", "type_id": 2, "type_name": "普通签到", "title": "签到",
         "status_code": 1, "status": "进行中", "participated": False,
         "time": "12-24 10:00", "start_time": "", "end_time": "",
         "attend_num": 30, "release_num": 50},
    ]
    fake.fetch_notices.return_value = [
        {"title": "作业发布", "createrName": "王老师", "sendTime": "2026-12-24 09:00:00",
         "isread": "0", "content": "<p>按时提交</p>",
         "attachment": '[{"attachmentType":25,"att_web":{"examOrWork":"work","title":"实验6"}}]'},
    ]

    def _fake_deadlines(course=None, horizon_days=90, only_courses=None, errors=None, **kwargs):
        if errors is not None:
            errors.append("体育课")
        return []

    fake.fetch_deadline_overview.side_effect = _fake_deadlines
    with patch.object(server, "_client", return_value=fake), \
         patch.object(server.term, "load", return_value=None):
        act_txt = server.list_course_activities("数字信号", ongoing_only=True, clazzid="9")
        assert "普通签到" in act_txt and "进行中" in act_txt and "未参与" in act_txt
        notice_txt = server.list_notices(unread_only=True)
        assert "[未读]" in notice_txt and "[work] 实验6" in notice_txt
        dl_txt = server.get_homework_deadlines()
        assert "体育课" in dl_txt
        st_txt = server.get_status()
        assert "数据目录" in st_txt


def test_parse_student_id_course_notices_wrong_and_safe_int():
    from xuexitong_mcp.client import (
        parse_activities, parse_course_notices, parse_student_id,
        parse_wrong_questions)

    html_id = '<p class="xuehao">学号/工号:2024001234</p><p class="xuehao">学号/工号:138****0000</p>'
    assert parse_student_id(html_id) == "2024001234"
    assert parse_student_id('<p class="xuehao">学号/工号:138****0000</p>') == "138****0000"

    cn_html = (
        '<ul class="course-details">'
        '<li><div class="label">课程公告：</div><div class="right-box">下周三交实验报告</div></li>'
        '<li><div class="label">教师介绍：</div><div class="right-box">张老师</div></li>'
        '</ul>'
    )
    cn = parse_course_notices(cn_html)
    assert cn == [
        {"label": "课程公告", "content": "下周三交实验报告"},
        {"label": "教师介绍", "content": "张老师"},
    ]

    assert parse_wrong_questions('<div class="empty-date">暂无错题</div>') == []
    wq_html = (
        '<div class="questionLi"><span class="colorShallow">(单选题)</span>'
        '<span class="qtContent">傅里叶变换性质是？</span>'
        '<div class="option-content">A. 线性</div>'
        '<div class="mark_answer">正确答案：A</div></div>'
    )
    wq = parse_wrong_questions(wq_html)
    assert len(wq) == 1 and wq[0]["type"] == "单选题" and "傅里叶" in wq[0]["stem"]
    assert wq[0]["options"] == ["A. 线性"] and "A" in wq[0]["answer"]

    # attendNum 为 "--" 等非数字不抛 ValueError
    acts = parse_activities({"result": 1, "data": {"activeList": [
        {"id": 1, "activeType": 2, "nameOne": "签到", "status": 2,
         "userStatus": 1, "attendNum": "--", "releaseNum": None},
    ]}})
    assert acts[0]["attend_num"] == 0 and acts[0]["release_num"] == 0


def test_mcp_current_term_only_guard_and_new_unlocked_tools():
    """验证缺缓存时 current_term_only=True 不静默扫全历史，且 3 个新解锁工具工作正常。"""
    from unittest.mock import Mock, patch
    from xuexitong_mcp import schedule, server

    fake = Mock()
    fake.ensure_login.return_value = Mock(ok=True, msg="ok")
    fake.find_course.return_value = {"name": "数字信号", "courseid": "1", "clazzid": "9", "cpi": "2"}
    fake.fetch_course_notices.return_value = [{"label": "课程公告", "content": "明早实验课"}]
    fake.fetch_wrong_questions.return_value = [
        {"index": 1, "type": "单选", "stem": "采样定理", "options": ["A. 2f"], "answer": "A"},
    ]
    fake.download_pan_file.return_value = {"path": "/tmp/a.pdf", "size": 1024, "name": "a.pdf"}

    from pathlib import Path
    from tempfile import TemporaryDirectory

    with TemporaryDirectory() as tmp, \
         patch.dict(os.environ, {"XXT_ALLOW_DIRS": tmp}, clear=False), \
         patch.object(server, "_client", return_value=fake), \
         patch.object(schedule, "cached_schedule", return_value=None), \
         patch.object(server.term, "load", return_value=None):
        msg = server.get_homework_deadlines(current_term_only=True)
        assert "本地尚无课表缓存" in msg
        fake.fetch_deadline_overview.assert_not_called()

        msg2 = server.get_progress_overview(current_term_only=True)
        assert "本地尚无课表缓存" in msg2
        fake.fetch_progress_overview.assert_not_called()

        assert "明早实验课" in server.list_course_notices("数字信号")
        assert "采样定理" in server.list_wrong_questions("数字信号")
        assert "/tmp/a.pdf" in server.download_pan_file("100", str(Path(tmp).resolve()))


def _imported_local_modules(path) -> set[str]:
    """收集包内文件通过 AST 导入的本地模块名。"""
    import ast
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in ("cli", "server"):
                    found.add(alias.name)
                elif alias.name.startswith("xuexitong_mcp."):
                    found.add(alias.name.split(".")[1])
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            if node.level > 0:
                if mod:
                    found.add(mod.split(".")[0])
                else:
                    found.update(alias.name for alias in node.names)
            elif mod == "xuexitong_mcp":
                found.update(alias.name for alias in node.names)
            elif mod.startswith("xuexitong_mcp."):
                found.add(mod.split(".")[1])
            elif mod in ("cli", "server"):
                found.add(mod)
    return found


def test_server_decoupled_from_cli():
    """架构约束：server.py 与 cli.py 互不导入。"""
    from pathlib import Path
    pkg_dir = Path(__file__).resolve().parents[1] / "xuexitong_mcp"
    assert "cli" not in _imported_local_modules(pkg_dir / "server.py"), "server.py 不应导入 cli"
    assert "server" not in _imported_local_modules(pkg_dir / "cli.py"), "cli.py 不应导入 server"


def test_shared_modules_import_direction():
    """架构约束：所有公共模块不得反向导入 cli 或 server。"""
    from pathlib import Path
    pkg_dir = Path(__file__).resolve().parents[1] / "xuexitong_mcp"
    excluded = {"__init__.py", "__main__.py", "cli.py", "server.py"}
    shared = sorted(p for p in pkg_dir.glob("*.py") if p.name not in excluded)
    names = {p.name for p in shared}
    for required in ("client.py", "schedule.py", "overview.py", "safety.py",
                     "render.py", "term.py", "homework_scan.py", "grades.py",
                     "attachments.py", "questions.py", "weekgrid.py"):
        assert required in names, f"缺少公共模块 {required}"
    for path in shared:
        imported = _imported_local_modules(path)
        assert "cli" not in imported, f"{path.name} 不得反向导入 cli"
        assert "server" not in imported, f"{path.name} 不得反向导入 server"


if __name__ == "__main__":
    fns = sorted((k, v) for k, v in globals().items() if k.startswith("test_"))
    for name, fn in fns:
        fn()
        print(f"  PASS {name}")
    print(f"cli tests: {len(fns)}/{len(fns)} passed")
