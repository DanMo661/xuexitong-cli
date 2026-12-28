"""合成作业列表和详情响应，不使用真实课程或分数。"""

import asyncio
import io
import json
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from xuexitong_mcp import cli, grades, server


def page(score, maximum):
    return (f'<div class="detailsHead"><div class="mark_title">得分: 123 分</div>'
            f'<div class="infoHead">满分：{maximum}</div><div class="resultNum">{score}</div></div>'
            '<div class="questionLi">得分: 99 分</div>')


class GradesTest(unittest.TestCase):
    def setUp(self):
        from xuexitong_mcp.client import ChaoxingClient
        self.c = ChaoxingClient.__new__(ChaoxingClient)
        self.c.session = requests.Session()
        self.c.timeout = 2
        self.addCleanup(self.c.session.close)
        self.c.ensure_login = Mock(return_value=Mock(ok=True))
        self.c.fetch_courses = Mock()
        self.c.fetch_homework = Mock()
        self.c.fetch_courses.return_value = [dict(name="测试课", clazzid=1)]
        self.entries = [dict(index=i, title=f"练习{i}", status=status,
                             url=f"https://mooc1.chaoxing.com/mooc-ans/mooc2/work/task?workId={i}&enc=secret")
                        for i, status in enumerate(["待批阅", "已完成", "未交", "已批改", "已批阅"], 1)]
        self.c.fetch_homework.return_value = {"items": self.entries}
        self.pages = [page("8 分", 10), page("18", 20), page("0", "10.5")]
        self.calls = []

        sleep = patch("xuexitong_mcp.grades.time.sleep")
        sleep.start()
        self.addCleanup(sleep.stop)
        http = patch("requests.adapters.HTTPAdapter.send", autospec=True, side_effect=self.send)
        http.start()
        self.addCleanup(http.stop)

    def send(self, adapter, request, **kwargs):
        self.assertEqual(adapter.max_retries.total, 0)
        self.calls.append(request.url)
        body = self.pages[len(self.calls) - 1]
        r = requests.Response()
        r.url, r.request, r.encoding = request.url, request, "utf-8"
        r.status_code = 429 if body == "limit" else 200
        r._content, r._content_consumed = body.encode(), True
        return r

    def test_rate_and_zero(self):
        result = grades.overview(self.c, "测试课")
        self.assertEqual(self.calls, [self.entries[i]["url"] for i in (1, 3, 4)])
        self.assertEqual(result["items"][2]["score"], 0)
        self.assertEqual(result["pageSummary"]["ratePercent"], 64.2)
        self.assertEqual(result["pageSummary"]["counted"], 3)
        self.assertTrue(result["complete"])
        self.assertNotIn("secret", json.dumps(result))

    def test_missing_and_invalid(self):
        self.pages = [page("暂未公布", 100), page("3", 0), page("12", 10)]
        result = grades.overview(self.c, "测试课")
        self.assertIsNone(result["items"][0]["score"])
        self.assertIsNone(result["pageSummary"]["ratePercent"])
        self.assertEqual(result["pageSummary"]["excluded"], 3)
        self.assertFalse(result["complete"])

    def test_header_only(self):
        self.assertEqual(grades.marks('<p>满分:100 得分: 66 分</p>'), (None, None))
        self.assertEqual(grades.marks('<div class="detailsHead">满分:100 智能分析 5.5 分</div>'), (5.5, 100))
        self.assertEqual(grades.marks(page("9", 10).replace('class="resultNum"', 'hidden')), (None, 10))

    def test_unsafe_entry_and_pagination(self):
        self.entries[1]["url"] = self.entries[1]["url"].replace("task", "dowork")
        result = grades.overview(self.c, "测试课", limit=1)
        self.assertEqual(result["nextOffset"], 1)
        self.assertFalse(self.calls)
        self.assertEqual(grades.overview(self.c, "测试课", offset=1, limit=1)["items"][0]["index"], 4)
        for args in [(-1, 1), (0, 31), (0, 0)]:
            with self.assertRaises(grades.GradeError):
                grades.overview(self.c, "测试课", "", *args)

    def test_ambiguous_course(self):
        self.c.fetch_courses.return_value.append(dict(name="测试课", clazzid=2))
        with self.assertRaises(grades.GradeError):
            grades.overview(self.c, "测试课")
        self.c.fetch_homework.assert_not_called()
        grades.overview(self.c, "测试课", "2")
        self.assertEqual(self.c.fetch_homework.call_args.args[0]["clazzid"], 2)

    def test_list_paused(self):
        self.c.fetch_courses.side_effect = grades.ScanPaused("需要验证")
        with patch.object(cli, "_client", return_value=self.c), patch.object(cli, "_stderr"):
            args = cli.build_parser().parse_args(["hw-grades", "测试课"])
            self.assertEqual(args.fn(args), 3)
        self.c.fetch_homework.assert_not_called()

    def test_interruption(self):
        for block in ["limit", '<div class="verify-mask">请完成验证</div>']:
            self.calls.clear()
            self.pages[1] = block
            r = grades.overview(self.c, "测试课")
            self.assertTrue(r["stopped"])
            self.assertEqual(len(self.calls), 2)
            self.assertIsNone(r["nextOffset"])
            self.assertEqual(r["pageSummary"]["counted"], 1)

    def test_cli_mcp(self):
        out = io.StringIO()
        with patch.object(cli, "_client", return_value=self.c), redirect_stdout(out):
            args = cli.build_parser().parse_args(["hw-grades", "测试课", "--limit", "2", "--json"])
            self.assertEqual(args.fn(args), 0)
        row = json.loads(out.getvalue())
        self.assertEqual(row["pageSummary"]["ratePercent"], 86.67)
        self.calls.clear()
        with patch.object(server, "_client", return_value=self.c):
            result = asyncio.run(server.mcp.call_tool("get_homework_grades", dict(course="测试课", limit=2)))
        blocks = getattr(result, "content", result)
        if isinstance(blocks, tuple):
            blocks = blocks[0]
        self.assertEqual(json.loads(blocks[0].text), row)
        fake = Mock()
        fake.ensure_login.side_effect = AssertionError("非法参数不应触发登录")
        with patch.object(server, "_client", return_value=fake):
            self.assertIn("参数错误", server.get_homework_grades("", limit=10))
            self.assertIn("参数错误", server.get_homework_grades("测试课", offset=-1))
            self.assertIn("参数错误", server.get_homework_grades("测试课", limit=31))
        with patch.object(cli, "_client", side_effect=AssertionError("非法分页不应触发登录")):
            a = cli.build_parser().parse_args(["hw-grades", "测试课", "--limit", "0"])
            self.assertEqual(a.fn(a), 1)


if __name__ == "__main__":
    unittest.main()
