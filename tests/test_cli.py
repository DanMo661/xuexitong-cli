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
    """CLI 纯函数层：CJK 宽度/截断/子命令装配（不碰网络）。"""
    from xuexitong_mcp import cli
    assert cli._w("数字信号处理") == 12
    assert cli._w("HW1") == 3
    assert cli._pad("ab", 5) == "ab   "
    assert cli._w(cli._clip("数字信号处理_DSP", 10)) <= 10
    assert cli._clip("abc", 10) == "abc"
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
    from xuexitong_mcp import cli as xxt
    fw = datetime(2026, 9, 7).date()
    sc = _fake_sc(fw, [
        _lesson("信号", 1, 1, 2, "1-20"),
        _lesson("物理", 1, 4, 1, "1-20"),
        _lesson("毛概", 5, 1, 2, "1-20"),
    ])
    now = datetime(2026, 10, 26, 7, 0)
    hit = xxt._next_lesson(sc, now)
    assert hit and hit[0] == 0 and hit[3] == "信号"
    assert hit[1] == datetime(2026, 10, 26, 8, 0)
    hit = xxt._next_lesson(sc, datetime(2026, 10, 26, 12, 0))
    assert hit and hit[0] == 0 and hit[3] == "物理"
    hit = xxt._next_lesson(sc, datetime(2026, 10, 30, 9, 30))
    assert hit and hit[0] == 3 and hit[3] == "信号"
    assert hit[1] == datetime(2026, 11, 2, 8, 0)


def test_cli_next_lesson_weeks_filter_and_none():
    from xuexitong_mcp import cli as xxt
    fw = datetime(2026, 9, 7).date()
    sc = _fake_sc(fw, [_lesson("单周课", 1, 1, 2, "2")])
    assert xxt._next_lesson(sc, datetime(2026, 10, 26, 7, 0)) is None
    hit = xxt._next_lesson(sc, datetime(2026, 9, 14, 7, 0))
    assert hit and hit[3] == "单周课" and hit[0] == 0
    sc2 = _fake_sc(fw, [_lesson("双段课", 1, 1, 1, "2,10")])
    hit = xxt._next_lesson(sc2, datetime(2026, 10, 26, 7, 0))
    assert hit and hit[3] == "双段课" and hit[0] == 14
    assert hit[1].date() == datetime(2026, 11, 9).date()
    sc3 = _fake_sc(fw, [_lesson("超界课", 3, 1, 1, "10")])
    assert xxt._next_lesson(sc3, datetime(2026, 10, 26, 7, 0)) is None


def test_cli_fmt_countdown():
    from xuexitong_mcp import cli as xxt
    assert xxt._fmt_countdown(45) == "45 分钟"
    assert xxt._fmt_countdown(60) == "1 小时"
    assert xxt._fmt_countdown(89) == "1 小时 29 分"
    assert xxt._fmt_countdown(1440) == "1 天"
    assert xxt._fmt_countdown(1500) == "1 天 1 小时"


def test_cli_today_rows_zero_network_shape():
    from xuexitong_mcp import cli as xxt
    fw = datetime(2026, 9, 7).date()
    sc = _fake_sc(fw, [
        _lesson("信号", 2, 1, 2, "1-20"),
        _lesson("无周串", 2, 4, 1, ""),
    ])
    rows = xxt._today_rows(sc)
    assert all(r[1] <= r[2] for r in rows)


def test_cli_hw_ls_lines_render():
    """hw-ls 行渲染：序号/截断标题/状态列（空状态→未知，超长截断）。"""
    from xuexitong_mcp import cli as xxt
    old = xxt._COLOR
    xxt._COLOR = False
    try:
        data = {"progress": (3, 5), "items": [
            {"index": 1, "title": "实验一 信号采样", "status": "已完成", "url": ""},
            {"index": 2, "title": "实验二 频谱分析", "status": "未提交", "url": ""},
            {"index": 3, "title": "实验三 滤波器设计", "status": "", "url": ""},
            {"index": 4, "title": "超长作业标题" * 20, "status": "待批阅", "url": ""},
        ]}
        lines = xxt._hw_ls_lines(data)
        assert len(lines) == 5 and lines[0].startswith("序号")
        assert lines[1].startswith("1") and "实验一 信号采样" in lines[1]
        assert "已完成" in lines[1]
        assert lines[2].startswith("2") and "未提交" in lines[2]
        assert "未知" in lines[3]
        assert "…" in lines[4] and "待批阅" in lines[4]
        for ln, st in ((lines[1], "已完成"), (lines[2], "未提交")):
            assert xxt._w(ln[:ln.index(st)]) == \
                xxt._w(lines[0][:lines[0].index("状态")])
        assert len(xxt._hw_ls_lines({"progress": None, "items": []})) == 1
    finally:
        xxt._COLOR = old


def test_cli_hw_status_style():
    from xuexitong_mcp import cli as xxt
    assert xxt._hw_status_style("已完成") == ("已完成", "green")
    assert xxt._hw_status_style("待批阅") == ("待批阅", "green")
    assert xxt._hw_status_style("未提交") == ("未提交", "yellow")
    assert xxt._hw_status_style("已截止") == ("已截止", "red")
    assert xxt._hw_status_style("") == ("未知", "gray")
    assert xxt._hw_status_style(None) == ("未知", "gray")


def test_cli_hw_info_lines():
    """hw-info 键值渲染：缺字段→"—"，双边时间拼"至"、单边不拼。"""
    from xuexitong_mcp import cli as xxt
    old = xxt._COLOR
    xxt._COLOR = False
    try:
        d = {"index": 2, "status": "已完成", "title": "实验4 整体调试实验报告",
             "question_count": 1, "full_score": 100,
             "start_time": "06-21 18:51", "deadline": "07-01 18:51",
             "score": "68"}
        lines = xxt._hw_info_lines(d)
        join = "\n".join(lines)
        assert len(lines) == 6
        assert "实验4 整体调试实验报告" in join
        assert "06-21 18:51 至 07-01 18:51" in join
        assert "100" in join and "68" in join and "已完成" in join
        empty = xxt._hw_info_lines({"index": 1, "status": ""})
        j2 = "\n".join(empty)
        assert "—" in j2 and " 至 " not in j2 and "未知" in j2
        one = xxt._hw_info_lines({"start_time": "06-21 18:51"})
        j3 = "\n".join(one)
        assert "06-21 18:51" in j3 and " 至 " not in j3
    finally:
        xxt._COLOR = old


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
    for argv in [["courses", "--json"], ["whoami", "--json"],
                 ["status", "--json"], ["today", "--json"],
                 ["next", "--json"], ["week", "1", "--json"],
                 ["hw", "--json"], ["hw-ls", "x", "--json"],
                 ["hw-info", "x", "1", "--json"],
                 ["hw-questions", "x", "1", "--json"],
                 ["exam", "--json"], ["notice", "--json"],
                 ["progress", "--json"], ["chapters", "x", "--json"],
                 ["materials", "x", "--json"], ["pan", "--json"]]:
        a = p.parse_args(argv)
        assert a.json is True, argv
    a = p.parse_args(["week", "2", "--grid"])
    assert a.grid is True and a.week == 2
    a = p.parse_args(["notice", "--kw", "考试"])
    assert a.kw == "考试"
    a = p.parse_args(["hw", "--course", "数图"])
    assert a.course == "数图"


def test_cli_notice_time_normalize():
    from xuexitong_mcp import cli as xxt
    assert xxt._notice_time({"sendTime": "2026-10-22 16:47:26"}) == \
        "2026-10-22 16:47"
    ms = 1761228446000
    for v in (ms, str(ms)):
        out = xxt._notice_time({"sendTime": v})
        assert len(out) == 16 and out[4] == "-" and out[10] == " ", v
    assert xxt._notice_time({}) == ""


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


if __name__ == "__main__":
    fns = sorted((k, v) for k, v in globals().items() if k.startswith("test_"))
    for name, fn in fns:
        fn()
        print(f"  PASS {name}")
    print(f"cli tests: {len(fns)}/{len(fns)} passed")
