# -*- coding: utf-8 -*-
"""终端样式原语与纯函数命令渲染单元测试。"""

import os
import sys
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from xuexitong_mcp import render


class RenderTest(unittest.TestCase):
    def setUp(self):
        self._old_color = render._COLOR
        render._COLOR = False

    def tearDown(self):
        render._COLOR = self._old_color

    def test_primitives_and_console_env(self):
        self.assertEqual(render.w("数字信号"), 8)
        self.assertEqual(render.w("e\u0301"), 1)
        self.assertEqual(render.pad("ab", 5, right=True), "ab   ")
        self.assertEqual(render.pad("ab", 5, right=False), "   ab")
        self.assertEqual(render.clip("abc", 5), "abc")
        self.assertLessEqual(render.w(render.clip("数字信号处理课程", 8)), 8)
        self.assertEqual(render.row(["a", "b"], [3, 3]), "a    b")
        self.assertEqual(render.jdt(datetime(2026, 10, 26, 9, 5)), "2026-10-26 09:05")
        self.assertIsNone(render.jdt(None))

        render._COLOR = True
        colored = render.c("告警", "bold", "red")
        self.assertIn("\033[1m", colored)
        self.assertEqual(render.w(colored), 4)
        self.assertEqual(render.c("plain", "unknown"), "plain")
        bar = render.progress_bar(5, 10, width=10)
        self.assertEqual(render.w(bar), 10)

        with patch.dict(os.environ, {"NO_COLOR": "1"}, clear=False):
            render.setup_console()
            self.assertFalse(render._COLOR)
        with patch.dict(os.environ, {"NO_COLOR": "", "FORCE_COLOR": "1"}, clear=False):
            render.setup_console()
            self.assertTrue(render._COLOR)

    def test_status_and_courses_lines(self):
        info = {
            "root": "/tmp/xxt",
            "xxt_home": "/tmp/xxt",
            "config_path": "/tmp/xxt/config.json",
            "config": True,
            "env_credentials": True,
            "cookies": True,
            "cookies_age_h": 1.5,
            "schedule_cache": "2026-10-26T08:00:00",
            "week": 9,
            "term_start": "2026-08-31",
            "lessons": 12,
            "login_ok": True,
            "name": "张三",
        }
        txt = "\n".join(render.status_lines(info))
        self.assertIn("[XXT_HOME]", txt)
        self.assertIn("环境变量 + config.json", txt)
        self.assertIn("12 节课", txt)
        self.assertIn("OK：张三", txt)

        rows = [
            {"name": "数字信号处理", "teacher": "王老师", "courseid": "10", "clazzid": "20"},
            {"name": "高等数学", "teacher": "", "courseid": "11", "clazzid": "21"},
        ]
        course_txt = "\n".join(
            render.courses_lines(rows, lambda r: r["courseid"] == "10", is_manual=True, has_schedule=False)
        )
        self.assertIn("★=手选", course_txt)
        self.assertIn("★ 数字信号处理", course_txt)
        self.assertIn("10/20", course_txt)

    def test_today_next_and_week_lines(self):
        day = date(2026, 10, 26)
        rows = [
            (1, datetime(2026, 10, 26, 8, 0), datetime(2026, 10, 26, 9, 50), "信号", "教三", "张"),
            (1, datetime(2026, 10, 26, 14, 0), datetime(2026, 10, 26, 15, 50), "物理", "教一", "李"),
        ]
        now = datetime(2026, 10, 26, 8, 55)
        t_txt = "\n".join(render.today_lines(rows, day, 9, now))
        self.assertIn("第 9 教学周", t_txt)
        self.assertIn("进行中", t_txt)
        self.assertIn("未开始", t_txt)
        self.assertIn("今天没有课", "\n".join(render.today_lines([], day, 9, now)))

        hit = (0, datetime(2026, 10, 26, 14, 0), datetime(2026, 10, 26, 15, 50), "物理", "教一", "李")
        n_txt = "\n".join(render.next_lesson_lines(hit, now))
        self.assertIn("物理", n_txt)
        self.assertIn("今天", n_txt)
        self.assertIn("未来两周没有课", "\n".join(render.next_lesson_lines(None, now)))

        w_txt = "\n".join(render.week_lines(rows, 9, day, day))
        self.assertIn("·今天", w_txt)
        self.assertIn("信号", w_txt)
        self.assertIn("这一周没有课", "\n".join(render.week_lines([], 9, day, day)))

    def test_deadlines_exam_notice_progress_chapters_activities(self):
        now = datetime(2026, 10, 26, 12, 0)
        hw_rows = [
            {"course": "信号", "title": "过期作业", "deadline_dt": datetime(2026, 10, 25, 12, 0)},
            {"course": "信号", "title": "今日作业", "deadline_dt": datetime(2026, 10, 26, 18, 0)},
            {"course": "信号", "title": "未知截止", "deadline_dt": None},
        ]
        hw_txt = "\n".join(render.hw_deadlines_lines(hw_rows, now))
        self.assertIn("已过期", hw_txt)
        self.assertIn("6 小时", hw_txt)
        self.assertIn("未知", hw_txt)

        exams = [{
            "name": "信号期末",
            "start": datetime(2026, 10, 27, 9, 0),
            "end": datetime(2026, 10, 27, 11, 0),
            "durationMin": "120",
            "status": "未开始",
            "score": "92",
        }]
        ex_txt = "\n".join(render.exam_lines(exams, date(2026, 9, 1), False, now))
        self.assertIn("2026-09-01", ex_txt)
        self.assertIn("92 分", ex_txt)

        notices = [{
            "title": "实验通知",
            "sender": "王老师",
            "time": "2026-10-26 10:00",
            "unread": True,
            "content": "请按时提交实验报告",
            "attachments": [{"kind": "work", "title": "实验一"}],
        }]
        nt_txt = "\n".join(render.notice_lines(notices, full=True))
        self.assertIn("● 实验通知", nt_txt)
        self.assertIn("[work]", nt_txt)
        self.assertIn("请按时提交实验报告", nt_txt)

        pr_txt = "\n".join(render.progress_lines([
            {"course": "信号", "done": 3, "total": 10},
            {"course": "高数", "done": 5, "total": 5},
        ]))
        self.assertIn("差 7 个", pr_txt)
        self.assertIn("已完成 ✓", pr_txt)

        ch_txt = "\n".join(render.chapters_lines(
            "信号", (1, 2), [(0, "第一章"), (1, "1.1 已完成"), (1, "1.2 1 个待完成")], todo_only=True
        ))
        self.assertNotIn("第一章", ch_txt)
        self.assertIn("1.2 1 个待完成", ch_txt)
        self.assertIn("共 1 个小节", ch_txt)

        ac_txt = "\n".join(render.activities_lines(
            "信号",
            [{"type_name": "签到", "title": "课前签到", "status_code": 1, "status": "进行中",
              "participated": False, "time": "10-26 08:00"}],
            ongoing_only=True,
        ))
        self.assertIn("课前签到", ac_txt)
        self.assertIn("未参与", ac_txt)

    def test_digest_json_and_lines(self):
        now = datetime(2026, 10, 26, 10, 0)
        brief = {
            "now": now,
            "today": now.date(),
            "offline": False,
            "has_schedule": True,
            "week": 9,
            "today_rows": [(1, datetime(2026, 10, 26, 8, 0), datetime(2026, 10, 26, 9, 50), "信号", "教三", "张")],
            "next_lesson": (0, datetime(2026, 10, 26, 14, 0), datetime(2026, 10, 26, 15, 50), "物理", "教一", "李"),
            "hw_rows": [{"course": "信号", "title": "实验1", "status": "未交", "deadline": "10-28 23:59",
                         "deadline_dt": datetime(2026, 10, 28, 23, 59)}],
            "hw_failed": [],
            "notices": [{"title": "新通知", "sender": "老师", "time": "2026-10-26 09:00",
                         "unread": True, "content": "正文内容", "attachments": []}],
        }
        payload = render.digest_json(brief)
        self.assertEqual(payload["date"], "2026-10-26")
        self.assertEqual(payload["today"][0]["state"], "已结束")
        self.assertEqual(payload["next"]["name"], "物理")
        self.assertEqual(payload["deadlines"][0]["deadline"], "2026-10-28 23:59")
        self.assertEqual(payload["notices"][0]["summary"], "正文内容")

        text = "\n".join(render.digest_lines(brief, days=7, notice_limit=5))
        self.assertIn("[今日课表]", text)
        self.assertIn("[下一节课]", text)
        self.assertIn("[待交作业", text)
        self.assertIn("[最新通知", text)


if __name__ == "__main__":
    unittest.main()
