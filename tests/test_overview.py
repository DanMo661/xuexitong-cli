# -*- coding: utf-8 -*-
"""公共查询、范围解析、进度去重、状态快照与简报聚合离线测试。"""

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, datetime
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from xuexitong_mcp import cli, overview, schedule, server, term
from xuexitong_mcp.homework_scan import ScanPaused


def _make_schedule(first_monday: date, lessons: list[dict]) -> dict:
    ms = int(datetime(first_monday.year, first_monday.month, first_monday.day, 4, 0).timestamp() * 1000)
    return {
        "saved_at": "2026-10-27T08:00:00",
        "lessons": lessons,
        "curriculum": {
            "firstWeekDate": ms,
            "maxWeek": 20,
            "lessonTimeConfigArray": ["8:00-8:50", "9:00-9:50", "14:00-14:50"],
        },
    }


class OverviewTest(unittest.TestCase):
    def test_schedule_helpers(self):
        fw = date(2026, 9, 7)
        sc = _make_schedule(fw, [
            {"name": "信号", "dayOfWeek": 1, "beginNumber": 1, "length": 2,
             "weeks": "1-3", "location": "教三", "teacherName": "张"},
            {"name": "实验", "dayOfWeek": 2, "beginNumber": 3, "length": 1,
             "weeks": "2", "location": "机房", "teacherName": "李"},
        ])
        with tempfile.TemporaryDirectory() as tmp:
            store = Path(tmp) / "store.json"
            store.write_text(json.dumps({"other_key": 42}), encoding="utf-8")
            written = schedule.save_schedule_cache(dict(sc), path=store)
            self.assertEqual(written, store)
            saved = json.loads(store.read_text(encoding="utf-8"))
            self.assertEqual(saved["other_key"], 42)
            self.assertIn("saved_at", saved["schedule_cache"])
            self.assertEqual(len(saved["schedule_cache"]["lessons"]), 2)

        mon1, rows1 = schedule.week_rows(sc, 1, ref_date=date(2026, 9, 7))
        self.assertEqual(mon1, date(2026, 9, 7))
        self.assertEqual([r[3] for r in rows1], ["信号"])

        mon2, rows2 = schedule.week_rows(sc, 2, ref_date=date(2026, 9, 14))
        self.assertEqual(mon2, date(2026, 9, 14))
        self.assertEqual([r[3] for r in rows2], ["信号", "实验"])

        # 无 firstWeekDate 时按参考日期推算周一
        sc_no_fw = {"lessons": sc["lessons"], "curriculum": {"lessonTimeConfigArray": ["8:00-8:50"]}}
        mon_fb, _ = schedule.week_rows(sc_no_fw, 1, ref_date=date(2026, 9, 9))
        self.assertEqual(mon_fb, date(2026, 9, 7))

        st, ed = datetime(2026, 9, 7, 8, 0), datetime(2026, 9, 7, 9, 50)
        self.assertEqual(schedule.lesson_state(st, ed, datetime(2026, 9, 7, 7, 59)), "未开始")
        self.assertEqual(schedule.lesson_state(st, ed, datetime(2026, 9, 7, 8, 30)), "进行中")
        self.assertEqual(schedule.lesson_state(st, ed, datetime(2026, 9, 7, 9, 51)), "已结束")

        self.assertEqual(schedule.relative_day_label(0), "今天")
        self.assertEqual(schedule.relative_day_label(1), "明天")
        self.assertEqual(schedule.relative_day_label(4), "4 天后")

    def test_local_status(self):
        fw = date(2026, 9, 7)
        sc = _make_schedule(fw, [{"name": "信号", "dayOfWeek": 1, "beginNumber": 1, "length": 2}])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "config.json").write_text("{}", encoding="utf-8")
            (root / "session_cookies.json").write_text("[]", encoding="utf-8")
            schedule.save_schedule_cache(sc, path=root / "store.json")
            env = {"XXT_HOME": tmp, "CHAOXING_PHONE": "13800000000", "CHAOXING_PASSWORD": "pw"}
            with patch.dict(os.environ, env, clear=False):
                info = overview.local_status(today=date(2026, 9, 14))
            self.assertEqual(info["root"], tmp)
            self.assertEqual(info["xxt_home"], tmp)
            self.assertTrue(info["config"])
            self.assertTrue(info["env_credentials"])
            self.assertTrue(info["cookies"])
            self.assertIn("cookies_age_h", info)
            self.assertEqual(info["week"], 2)
            self.assertEqual(info["term_start"], "2026-09-07")
            self.assertEqual(info["lessons"], 1)

            # 无课表缓存且无凭据文件时省略缓存字段
            (root / "store.json").unlink()
            (root / "config.json").unlink()
            (root / "session_cookies.json").unlink()
            env_empty = {"XXT_HOME": tmp, "CHAOXING_PHONE": "", "CHAOXING_PASSWORD": ""}
            with patch.dict(os.environ, env_empty, clear=False):
                info2 = overview.local_status(today=date(2026, 9, 14))
            self.assertFalse(info2["config"])
            self.assertFalse(info2["env_credentials"])
            self.assertFalse(info2["cookies"])
            self.assertNotIn("lessons", info2)

    def test_resolve_course_scope(self):
        client = Mock()
        manual = term.ManualTerm(frozenset({"1/10"}))
        sc = {"lessons": [{"name": "数字信号处理"}, {"name": "高等数学"}]}

        # current_term_only=False 始终返回 None，不查手选名单与课表
        with patch.object(term, "load", side_effect=AssertionError("不应读手选名单")):
            self.assertIsNone(overview.resolve_course_scope(client, current_term_only=False))

        # 已设手选名单时优先返回 ManualTerm
        with patch.object(term, "load", return_value=manual):
            self.assertEqual(overview.resolve_course_scope(client, current_term_only=None), manual)
            self.assertEqual(overview.resolve_course_scope(client, current_term_only=True), manual)

        # 未设手选名单时的默认分支、单课直查、缺缓存拦截与下推筛选
        with patch.object(term, "load", return_value=None):
            self.assertIsNone(overview.resolve_course_scope(client, current_term_only=None))
            self.assertIsNone(overview.resolve_course_scope(
                client, current_term_only=True, course="信号", pushdown_course=False))
            with patch.object(schedule, "cached_schedule", return_value=None):
                with self.assertRaisesRegex(ValueError, "本地尚无课表缓存"):
                    overview.resolve_course_scope(
                        client, current_term_only=True, allow_schedule_fetch=False)
            with patch.object(schedule, "term_schedule", return_value=sc):
                self.assertEqual(
                    overview.resolve_course_scope(client, current_term_only=True, allow_schedule_fetch=True),
                    {"数字信号处理", "高等数学"},
                )
                self.assertEqual(
                    overview.resolve_course_scope(
                        client, current_term_only=True, course="信号",
                        allow_schedule_fetch=True, pushdown_course=True,
                    ),
                    {"数字信号处理"},
                )
                with self.assertRaisesRegex(ValueError, "没有包含"):
                    overview.resolve_course_scope(
                        client, current_term_only=True, course="不存在",
                        allow_schedule_fetch=True, pushdown_course=True,
                    )

    def test_dedupe_and_query_progress_overview(self):
        raw = [
            {"course": "数字信号", "done": 10, "total": 10, "error": None},
            {"course": "数字信号", "done": 3, "total": 20, "error": None},
            {"course": "高等数学", "done": 15, "total": 15, "error": None},
            {"course": "大学物理", "done": 1, "total": 5, "error": None},
            {"course": "体育课", "done": None, "total": None, "error": "无进度数据"},
        ]
        deduped = overview.dedupe_progress_rows(raw)
        # total 优先保留 3/20，再按未完成数 17 > 4 > 0 > 失败 排序
        self.assertEqual([r["course"] for r in deduped], ["数字信号", "大学物理", "高等数学", "体育课"])
        self.assertEqual((deduped[0]["done"], deduped[0]["total"]), (3, 20))

        client = Mock()
        client.ensure_login.return_value = Mock(ok=True, msg="ok")
        client.fetch_progress_overview.return_value = raw
        res_todo = overview.query_progress_overview(client, current_term_only=False, include_completed=False)
        self.assertEqual([r["course"] for r in res_todo["items"]], ["数字信号", "大学物理"])
        self.assertEqual([r["course"] for r in res_todo["failed"]], ["体育课"])
        self.assertEqual(res_todo["ok_count"], 3)

        # CLI --all --json 与 MCP 均使用同一去重与排序规则
        out = io.StringIO()
        err = io.StringIO()
        args = cli.build_parser().parse_args(["progress", "--all-courses", "--all", "--json"])
        with patch.object(cli, "_client", return_value=client), redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(args.fn(args), 0)
        parsed = json.loads(out.getvalue())
        self.assertEqual([r["course"] for r in parsed], ["数字信号", "大学物理", "高等数学"])
        self.assertEqual(parsed[0]["left"], 17)
        self.assertIn("体育课", err.getvalue())

        with patch.object(server, "_client", return_value=client):
            text = server.get_progress_overview(current_term_only=False)
        self.assertLess(text.index("数字信号"), text.index("大学物理"))
        self.assertLess(text.index("大学物理"), text.index("高等数学"))
        self.assertIn("3/20", text)

    def test_query_homework_deadlines(self):
        client = Mock()
        with self.assertRaises(ValueError):
            overview.query_homework_deadlines(client, horizon_days=0)
        with self.assertRaises(ValueError):
            overview.query_homework_deadlines(client, refresh=True, resume=True)

        # 正常查询 + 失败列表 + CLI 下推后过滤
        def fake_fetch(course=None, horizon_days=90, only_courses=None, errors=None, refresh=False, resume=False):
            if errors is not None:
                errors.append("体育")
            return [
                {"course": "数字信号", "title": "实验1", "status": "未交", "deadline": "12-30 23:59", "deadline_dt": None},
                {"course": "高等数学", "title": "习题1", "status": "未交", "deadline": "12-31 23:59", "deadline_dt": None},
            ]

        client.fetch_deadline_overview.side_effect = fake_fetch
        res = overview.query_homework_deadlines(
            client, course="信号", horizon_days=30, current_term_only=False, pushdown_course=True,
        )
        self.assertEqual([r["course"] for r in res["rows"]], ["数字信号"])
        self.assertEqual(res["failed"], ["体育"])
        self.assertIsNone(res["paused"])

        # 触发 ScanPaused 时保留部分结果与暂停文案
        partial = [{"course": "数字信号", "title": "实验1", "status": "未交", "deadline": None, "deadline_dt": None}]
        client.fetch_deadline_overview.side_effect = ScanPaused("访问受限", partial)
        res_p = overview.query_homework_deadlines(client, current_term_only=False)
        self.assertIn("访问受限", res_p["paused"])
        self.assertEqual(res_p["rows"], partial)

        # CLI hw 下推无匹配课程时返回退出码 1
        client.ensure_login.return_value = Mock(ok=True, msg="ok")
        err = io.StringIO()
        args = cli.build_parser().parse_args(["hw", "--course", "不存在"])
        with patch.object(cli, "_client", return_value=client), \
                patch.object(term, "load", return_value=None), \
                patch.object(schedule, "term_schedule", return_value={"lessons": [{"name": "信号"}]}), \
                redirect_stderr(err):
            self.assertEqual(args.fn(args), 1)
        self.assertIn("没有包含", err.getvalue())

    def test_query_exams_and_cli_mcp(self):
        raw_exams = [
            ["", "往年物理", "2025-06-20 09:00 至 2025-06-20 11:00", "120", "已结束", "已交", "88", "线上", ""],
            ["", "数字信号期末", "2026-12-20 09:00 至 2026-12-20 11:00", "120", "未开始", "未交", "---", "线上", ""],
            ["", "高数期中", "2026-11-01 14:00 至 2026-11-01 16:00", "120", "已结束", "已交", "95", "线上", ""],
        ]
        client = Mock()
        client.ensure_login.return_value = Mock(ok=True, msg="ok")
        client.fetch_exams.return_value = raw_exams

        # require_cache=True 且无缓存时直接提示且不发网络请求
        with patch.object(schedule, "cached_schedule", return_value=None):
            res_missing = overview.query_exams(client, current_term_only=True, require_cache=True)
            self.assertTrue(res_missing["missing_cache"])
            client.fetch_exams.assert_not_called()
            with patch.object(server, "_client", return_value=client):
                self.assertIn("本地尚无课表缓存", server.list_exams(current_term_only=True))
                client.fetch_exams.assert_not_called()

            # require_cache=False 时降级返回全部解析结果
            res_all = overview.query_exams(client, current_term_only=True, require_cache=False)
            self.assertFalse(res_all["missing_cache"])
            self.assertEqual(len(res_all["items"]), 3)

        # 有缓存时按开学日期与关键词联合筛选
        sc = _make_schedule(date(2026, 9, 1), [{"name": "数字信号"}])
        with patch.object(schedule, "cached_schedule", return_value=sc):
            res_term = overview.query_exams(client, current_term_only=True, require_cache=True)
            self.assertEqual([r["name"] for r in res_term["items"]], ["数字信号期末", "高数期中"])
            res_kw = overview.query_exams(client, course="信号", current_term_only=True, require_cache=True)
            self.assertEqual([r["name"] for r in res_kw["items"]], ["数字信号期末"])

            out = io.StringIO()
            args = cli.build_parser().parse_args(["exam", "--course", "信号", "--json"])
            with patch.object(cli, "_client", return_value=client), redirect_stdout(out):
                self.assertEqual(args.fn(args), 0)
            self.assertEqual([r["name"] for r in json.loads(out.getvalue())], ["数字信号期末"])

            with patch.object(server, "_client", return_value=client):
                txt = server.list_exams(course="信号", current_term_only=True)
            self.assertIn("数字信号期末", txt)
            self.assertNotIn("往年物理", txt)

        # 无法解析行且无筛选条件时 MCP 保留原始表格回退
        client.fetch_exams.return_value = [["", "特殊考试", "待定", "90", "未开始", "未交", "-", "线下", ""]]
        with patch.object(server, "_client", return_value=client):
            fallback = server.list_exams()
        self.assertIn("特殊考试", fallback)

    def test_normalize_and_query_notices(self):
        client = Mock()
        with self.assertRaises(ValueError):
            overview.query_notices(client, limit=0)

        client.fetch_notices.return_value = [{
            "title": "  实验安排  ",
            "sender": "助教",
            "sendTime": "2026-12-20 10:30:00",
            "isread": "0",
            "content": "<p>明天交<b>报告</b></p>",
            "attachment": json.dumps([{"attachmentType": 25, "att_web": {"examOrWork": "work", "title": "实验三"}}]),
            "imgs": ["a.png", "b.png"],
        }]
        items = overview.query_notices(client, limit=250, unread_only=True, keyword="实验", attachment_type="work")
        self.assertEqual(client.fetch_notices.call_args.kwargs["limit"], 100)
        self.assertEqual(len(items), 1)
        it = items[0]
        self.assertEqual(it["title"], "实验安排")
        self.assertEqual(it["sender"], "助教")
        self.assertEqual(it["time"], "2026-12-20 10:30")
        self.assertTrue(it["unread"])
        self.assertIn("报告", it["content"])
        self.assertEqual(it["image_count"], 2)
        self.assertEqual(it["attachments"][0]["kind"], "work")

        client.ensure_login.return_value = Mock(ok=True, msg="ok")
        out = io.StringIO()
        args = cli.build_parser().parse_args(["notice", "--unread", "--json"])
        with patch.object(cli, "_client", return_value=client), redirect_stdout(out):
            self.assertEqual(args.fn(args), 0)
        j = json.loads(out.getvalue())
        self.assertEqual(j[0]["title"], "实验安排")
        self.assertTrue(j[0]["unread"])

    def test_build_daily_brief_and_cli_mcp(self):
        # 1) 离线模式零网络
        with patch.object(schedule, "cached_schedule", return_value=None):
            brief = overview.build_daily_brief(None, offline=True)
        self.assertTrue(brief["offline"])
        self.assertFalse(brief["has_schedule"])
        self.assertEqual(brief["today_rows"], [])

        # 2) 在线且课表拉取失败允许降级：跳过作业扫描，但仍拉取通知
        client = Mock()
        client.ensure_login.return_value = Mock(ok=True, msg="ok")
        client.fetch_notices.return_value = [
            {"title": "调课通知", "createrName": "教务处", "sendTime": "2026-12-24 08:00:00", "isread": "0", "content": "调课"}
        ]
        with patch.object(schedule, "cached_schedule", return_value=None), \
                patch.object(term, "load", return_value=None), \
                patch.object(schedule, "term_schedule", side_effect=RuntimeError("timeout")):
            brief2 = overview.build_daily_brief(client, offline=False, allow_schedule_fetch_failure=True)
        self.assertTrue(brief2["hw_skipped_no_cache"])
        client.fetch_deadline_overview.assert_not_called()
        self.assertEqual(len(brief2["notices"]), 1)
        self.assertEqual(brief2["notices"][0]["title"], "调课通知")

        # 3) 作业扫描触发 ScanPaused：必须在拉通知前中断，CLI 返回 3 且 JSON 标 complete=False
        client.fetch_notices.reset_mock()
        client.fetch_deadline_overview.side_effect = ScanPaused("触发验证")
        sc = {"lessons": [{"name": "信号"}]}
        out, err = io.StringIO(), io.StringIO()
        args = cli.build_parser().parse_args(["digest", "--json"])
        with patch.object(cli, "_client", return_value=client), \
                patch.object(schedule, "cached_schedule", return_value=sc), \
                patch.object(schedule, "today_rows", return_value=[]), \
                patch.object(schedule, "next_lesson", return_value=None), \
                patch.object(term, "load", return_value=None), \
                redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(args.fn(args), 3)
        client.fetch_notices.assert_not_called()
        self.assertFalse(json.loads(out.getvalue())["complete"])

        # 4) CLI 手选模式作业异常返回退出码 1 且不拉通知
        client.fetch_deadline_overview.side_effect = ValueError("手选课程已失效")
        err2 = io.StringIO()
        args2 = cli.build_parser().parse_args(["digest"])
        with patch.object(cli, "_client", return_value=client), \
                patch.object(schedule, "cached_schedule", return_value=None), \
                patch.object(term, "load", return_value=term.ManualTerm(frozenset({"1/10"}))), \
                redirect_stderr(err2):
            self.assertEqual(args2.fn(args2), 1)
        client.fetch_notices.assert_not_called()
        self.assertIn("手选课程已失效", err2.getvalue())

        # 5) 通知失败独立捕获，不影响简报其余段落
        client.fetch_deadline_overview.side_effect = None
        client.fetch_deadline_overview.return_value = []
        client.fetch_notices.side_effect = RuntimeError("notice down")
        with patch.object(server, "_client", return_value=client), \
                patch.object(schedule, "cached_schedule", return_value=sc), \
                patch.object(schedule, "today_rows", return_value=[]), \
                patch.object(schedule, "next_lesson", return_value=None), \
                patch.object(term, "load", return_value=None):
            txt = server.get_daily_brief()
        self.assertIn("通知获取失败", txt)
        self.assertIn("没有待完成作业", txt)

    def test_cmd_refresh_preserves_store_and_guards_empty(self):
        fw = date(2026, 9, 7)
        sc = _make_schedule(fw, [{"name": "信号", "dayOfWeek": 1, "beginNumber": 1, "length": 2}])
        client = Mock()
        client.ensure_login.return_value = Mock(ok=True, msg="ok")
        client.fetch_schedule_full.return_value = sc
        with tempfile.TemporaryDirectory() as tmp:
            store = Path(tmp) / "store.json"
            store.write_text(json.dumps({"keep": True}), encoding="utf-8")
            out = io.StringIO()
            args = cli.build_parser().parse_args(["refresh", "--json"])
            with patch.dict(os.environ, {"XXT_HOME": tmp}, clear=False), \
                    patch.object(cli, "_client", return_value=client), \
                    redirect_stdout(out):
                self.assertEqual(args.fn(args), 0)
            payload = json.loads(out.getvalue())
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["lessons"], 1)
            stored = json.loads(store.read_text(encoding="utf-8"))
            self.assertTrue(stored["keep"])
            self.assertEqual(len(stored["schedule_cache"]["lessons"]), 1)

            # 空课表不得覆盖已有缓存
            client.fetch_schedule_full.return_value = {"lessons": [], "curriculum": {}}
            out2 = io.StringIO()
            with patch.dict(os.environ, {"XXT_HOME": tmp}, clear=False), \
                    patch.object(cli, "_client", return_value=client), \
                    redirect_stdout(out2):
                self.assertEqual(args.fn(args), 1)
            stored2 = json.loads(store.read_text(encoding="utf-8"))
            self.assertEqual(len(stored2["schedule_cache"]["lessons"]), 1)


if __name__ == "__main__":
    unittest.main()
