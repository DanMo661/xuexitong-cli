"""本学期名单离线测试。模拟账号和课程，检查实际逐课查询范围。"""

import asyncio
import io
import json
import sys
import tempfile
import unittest
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from xuexitong_mcp import cli, schedule, server, term
from xuexitong_mcp.client import ChaoxingClient


class TermTest(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.client = c = ChaoxingClient(str(self.root))
        self.addCleanup(c.session.close)
        c.ensure_login = Mock(return_value=Mock(ok=True))
        c._base_html = "var uid = '101';"
        c.session.request = Mock(side_effect=AssertionError("禁止联网"))
        self.rows = [
            dict(name="电路", teacher="甲", courseid="1", clazzid="10", cpi="secret"),
            dict(name="电路", teacher="乙", courseid="1", clazzid="11", cpi="secret"),
            dict(name="电路实验", teacher="丙", courseid="2", clazzid="12", cpi="secret"),
        ]
        c.fetch_courses = Mock(return_value=self.rows)
        c.fetch_homework = Mock(side_effect=lambda co: {"items": [
            {"title": "作业" + co["clazzid"], "status": "未交", "url": ""}]})
        c.fetch_chapters = Mock(return_value={"progress": (1, 3)})
        for module in (cli, server):
            stack.enter_context(patch.object(module, "_client", return_value=c))
        self.cache = stack.enter_context(patch.object(schedule, "cached_schedule", return_value=None))
        self.schedule = stack.enter_context(patch.object(schedule, "term_schedule",
                                                      side_effect=AssertionError("不应拉取整学期课表")))

    def command(self, *args):
        parsed = cli.build_parser().parse_args([*args, "--json"])
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(parsed.fn(parsed), 0)
        return json.loads(buf.getvalue())

    def choose(self, *indices):
        self.command("term", "list")
        return self.command("term", "set", *map(str, indices))

    def test_no_schedule(self):
        self.assertEqual(len(self.choose(2, 2)["courses"]), 1)
        self.assertEqual([r["active"] for r in self.command("courses")], [False, True, False])
        self.assertEqual([r["title"] for r in self.command("hw")], ["作业11"])
        self.command("progress")
        self.assertEqual(self.client.fetch_chapters.call_args.args[0]["clazzid"], "11")
        self.client.fetch_homework.assert_called_once()
        self.client.fetch_chapters.assert_called_once()
        self.schedule.assert_not_called()

    def test_digest_and_explicit_all(self):
        self.choose(1)
        self.assertEqual(len(self.command("digest", "--notices", "0")["deadlines"]), 1)
        self.assertIn("作业10", server.get_daily_brief(notice_limit=0))
        self.schedule.assert_not_called()
        self.assertEqual(len(self.command("hw", "--all-courses")), 3)
        self.assertIn("作业12", server.get_homework_deadlines(current_term_only=False))
        self.assertNotIn("作业12", server.get_homework_deadlines())
        self.assertIn("作业10", server.get_homework_deadlines(current_term_only=True))

    def test_keyword_and_same_name(self):
        self.choose(1, 2)
        rows = self.command("hw", "--course", "电路")
        self.assertEqual(len(set(r["course"] for r in rows)), 2)
        self.assertNotIn("作业12", server.get_homework_deadlines(course="电路"))
        self.assertIn("2 门课", server.get_progress_overview())
        self.client.fetch_homework.reset_mock()
        self.assertIn("没有匹配", server.get_homework_deadlines(course="实验"))
        self.client.fetch_homework.assert_not_called()

    def test_order_and_bad_indices(self):
        self.choose(2)
        for bad in ([], [0], [-1], [1, 4], [True]):
            with self.assertRaises(ValueError):
                term.manage(self.client, "set", bad)
        self.rows.reverse()
        with self.assertRaisesRegex(ValueError, "顺序"):
            term.manage(self.client, "set", [1])
        self.assertEqual(self.command("hw")[0]["title"], "作业11")

    def test_missing_and_corrupt(self):
        self.choose(1, 3)
        self.rows.pop()
        self.assertEqual(self.command("term", "list")["missing"], 1)
        self.assertIn("失效", server.get_homework_deadlines())
        self.client.fetch_homework.assert_not_called()
        next(self.root.rglob("*.json")).write_text("[]", encoding="utf-8")
        self.assertIn("格式异常", server.get_progress_overview())
        self.client.fetch_chapters.assert_not_called()
        self.command("term", "clear")
        self.assertIsNone(term.load(self.client))

    def test_account_and_storage(self):
        self.choose(1)
        for path in self.root.rglob("*"):
            if path.is_file():
                data = path.read_text(encoding="utf-8")
                self.assertNotIn("secret", data)
                self.assertNotIn("电路", data)
        self.client._base_html = "var uid='202';"
        self.assertIsNone(term.load(self.client))
        self.choose(3)
        self.client._base_html = "var uid='101';"
        self.assertEqual(self.command("hw")[0]["title"], "作业10")
        self.client._base_html = "登录失效"
        with self.assertRaises(ValueError):
            term.load(self.client)

    def test_clear_and_fallback(self):
        self.choose(1)
        self.command("term", "clear")
        self.assertIn("本地尚无课表缓存", server.get_homework_deadlines(current_term_only=True))
        self.cache.return_value = {"lessons": [{"name": "电路实验"}]}
        self.assertIn("作业12", server.get_homework_deadlines(current_term_only=True))
        self.assertEqual(len(self.command("term", "list")["courses"]), 3)

    def test_blank_filter(self):
        args = cli.build_parser().parse_args(["hw", "--course", " "])
        with redirect_stderr(io.StringIO()):
            self.assertEqual(args.fn(args), 1)
        self.client.ensure_login.assert_not_called()

    def test_mcp_roundtrip(self):
        async def call(name, **kwargs):
            result = await server.mcp.call_tool(name, kwargs)
            blocks = getattr(result, "content", result)
            if isinstance(blocks, tuple):
                blocks = blocks[0]
            return json.loads(blocks[0].text)

        self.assertEqual(len(asyncio.run(call("list_term_courses"))["courses"]), 3)
        result = asyncio.run(call("set_term_courses", indices=[3]))
        self.assertEqual(result["courses"][0]["clazzid"], "12")
        self.assertEqual(self.command("hw")[0]["title"], "作业12")
        self.assertEqual(asyncio.run(call("clear_term_courses"))["source"], "default")


if __name__ == "__main__":
    unittest.main()
