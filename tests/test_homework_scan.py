"""在 requests 适配器边界模拟学习通，覆盖真实解析、重定向与跨进程缓存路径。"""

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from xuexitong_mcp import cli, schedule, server
from xuexitong_mcp.client import ChaoxingClient, URL_STUMIDDLE, URL_WORKLIST
from xuexitong_mcp.homework_scan import ScanPaused, LIST_TTL, DETAIL_TTL, UNKNOWN_TTL


TASK = "https://mooc1.chaoxing.com/mooc-ans/mooc2/work/task"
DETAIL = "作答时间: 01-01 10:00 至 01-02 11:00"
VERIFY = '<div class="verify-mask">请完成<span>人机</span>验证</div>'


class ScanTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.calls = []
        self.replies = {}
        self.lists = {"1": [11], "2": [21, 22], "3": [31]}
        self.signature = "secret-signature"
        self.now = 1800000000
        clock = patch("xuexitong_mcp.homework_scan.time.time", side_effect=lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)
        transport = patch("requests.adapters.HTTPAdapter.send", autospec=True, side_effect=self.send)
        transport.start()
        self.addCleanup(transport.stop)
        self.c = self.client()

    def client(self, uid="123456"):
        c = ChaoxingClient(str(self.root))
        self.addCleanup(c.session.close)
        c._base_html = f"var uid = '{uid}';"
        c.ensure_login = Mock(return_value=Mock(ok=True))
        c.fetch_courses = Mock(return_value=[dict(courseid=k, clazzid="9", cpi="secret-cpi", name="课"+k)
                                             for k in self.lists])
        c.fetch_notices = Mock(return_value=[])
        return c

    def listing(self, course):
        return "".join(
            f'<li onclick="goTask(this);" data="{TASK}?workId={i}&enc={self.signature}">'
            f'<p class="overHidden2 fl">题{i}</p><p class="status fl">未交</p></li>'
            for i in self.lists[course]) or "暂无作业"

    def send(self, adapter, request, **kwargs):
        self.assertEqual(adapter.max_retries.total, 0)
        self.assertEqual(request.method, "GET")
        url = request.url.split("?")[0]
        args = parse_qs(urlsplit(request.url).query)
        if url == URL_STUMIDDLE:
            key = "menu" + args["courseid"][0]
            html = '<input id="workEnc" value="secret-token">'
        elif url == URL_WORKLIST:
            course = args["courseId"][0]
            key, html = "list" + course, self.listing(course)
        elif url == TASK:
            key, html = args["workId"][0], DETAIL
        else:
            self.fail("发生意外网络请求")
        self.calls.append(key)
        status, body, location = self.replies.get(key, (200, html, ""))
        response = requests.Response()
        response.request, response.url = request, request.url
        response.status_code = status
        response.encoding = "utf-8"
        response._content = body.encode()
        response._content_consumed = True
        if location:
            response.headers["Location"] = location
        return response

    def scan(self, **kwargs):
        return self.c.fetch_deadline_overview(horizon_days=400, **kwargs)

    def test_incremental_and_refresh(self):
        self.assertEqual(len(self.scan()), 4)
        self.assertEqual(len(self.calls), 10)
        self.calls.clear()
        self.c = self.client()
        self.assertEqual(self.scan()[0]["deadline"], "01-02 11:00")
        self.assertFalse(self.calls)
        self.now += LIST_TTL
        self.signature = "new-signature"
        self.lists["2"] = [21, 23]
        rows = self.scan()
        self.assertEqual({r["title"] for r in rows}, {"题11", "题21", "题23", "题31"})
        self.assertEqual([k for k in self.calls if k.isdigit()], ["23"])
        self.calls.clear()
        self.scan(refresh=True)
        self.assertEqual(len(self.calls), 10)

    def test_expiry(self):
        self.replies["11"] = (200, "无截止", "")
        self.scan()
        self.calls.clear()
        self.now += UNKNOWN_TTL
        self.scan()
        self.assertEqual([k for k in self.calls if k.isdigit()], ["11"])
        self.calls.clear()
        self.now += DETAIL_TTL
        self.scan()
        self.assertEqual(len(self.calls), 10)

    def test_pause_and_resume(self):
        self.replies["22"] = (200, VERIFY, "")
        with self.assertRaises(ScanPaused) as stopped:
            self.scan()
        self.assertEqual(len(stopped.exception.rows), 3)
        self.assertEqual(self.calls[-1], "22")
        self.assertNotIn("menu3", self.calls)
        self.calls.clear()
        self.c = self.client()
        self.now += LIST_TTL + 1
        for refresh in (False, True):
            with self.assertRaises(ScanPaused):
                self.scan(refresh=refresh)
        self.c.fetch_courses.assert_not_called()
        self.assertFalse(self.calls)
        for file in self.root.rglob("*"):
            if file.is_file():
                for secret in (b"secret-", b"https://", b"verify-mask", b"123456"):
                    self.assertNotIn(secret, file.read_bytes())
        self.replies.clear()
        self.assertEqual(len(self.scan(resume=True)), 4)
        self.assertEqual(self.calls, ["menu2", "list2", "22", "menu3", "list3", "31"])
        self.calls.clear()
        self.scan()
        # 续查复用旧结果不能重置其时间戳。普通查询重新核对已过期的第一门课。
        self.assertEqual(self.calls, ["menu1", "list1"])
        self.calls.clear()
        self.scan()
        self.assertFalse(self.calls)
        with self.assertRaises(ValueError):
            self.scan(resume=True)

    def test_limits_and_redirect(self):
        for index, reply in enumerate([(429, "", ""), (403, "", ""),
                                       (302, "", "/antispiderShowVerify.ac"),
                                       (200, "9010 请输入验证码", ""), (200, "访问过于频繁", "")]):
            self.c = self.client(str(101 + index))
            self.calls.clear()
            self.replies["list1"] = reply
            with self.assertRaises(ScanPaused):
                self.scan()
            self.assertEqual(self.calls, ["menu1", "list1"])

    def test_hidden_dialog_and_no_answer_page(self):
        self.replies["menu1"] = (200, '<input id="workEnc" value="x"><div hidden>'+VERIFY+'</div>', "")
        self.replies["11"] = (302, "", "/mooc-ans/mooc2/work/dowork")
        rows = self.scan()
        self.assertEqual(len(rows), 4)
        self.assertIsNone(next(r for r in rows if r["title"] == "题11")["deadline"])

    def test_accounts_and_classes(self):
        self.scan()
        self.calls.clear()
        self.c.fetch_courses.return_value[0]["clazzid"] = "77"
        self.scan()
        self.assertEqual(self.calls, ["menu1", "list1", "11"])
        self.c = self.client("789")
        self.calls.clear()
        self.scan()
        self.assertEqual(len(self.calls), 10)

    def test_malformed_list(self):
        self.replies["list1"] = (200, "unknown", "")
        failed = []
        self.scan(errors=failed)
        self.assertEqual(failed, ["课1"])
        self.calls.clear()
        self.replies.clear()
        self.scan()
        self.assertEqual(self.calls, ["menu1", "list1", "11"])

    def test_cli_and_mcp(self):
        self.replies["11"] = (429, "", "")
        args = cli.build_parser().parse_args(["hw", "--all-courses", "--json"])
        out = io.StringIO()
        with patch.object(cli, "_client", return_value=self.c), redirect_stdout(out), redirect_stderr(io.StringIO()):
            self.assertEqual(args.fn(args), 3)
        self.assertFalse(json.loads(out.getvalue())["complete"])
        self.calls.clear()
        with patch.object(server, "_client", return_value=self.c), \
                patch.object(schedule, "cached_schedule", return_value={"lessons": []}):
            self.assertIn("已暂停", server.get_homework_deadlines(refresh=True))
            self.assertFalse(self.calls)
            self.replies.clear()
            self.assertIn("题11", server.get_homework_deadlines(resume=True, horizon_days=400))

    def test_submitted_and_changed_status(self):
        self.scan()
        self.calls.clear()
        self.now += LIST_TTL
        self.replies["list2"] = (200, self.listing("2").replace("未交", "待批阅", 1)
                                 .replace("未交", "打回重做"), "")
        rows = self.scan()
        self.assertNotIn("题21", [r["title"] for r in rows])
        self.assertEqual([k for k in self.calls if k.isdigit()], ["22"])

    def test_repeated_challenge_and_account_isolation(self):
        self.replies["menu2"] = (403, "", "")
        with self.assertRaises(ScanPaused):
            self.scan()
        self.calls.clear()
        with self.assertRaises(ScanPaused):
            self.scan(resume=True)
        self.assertEqual(self.calls, ["menu2"])
        self.replies.clear()
        self.assertEqual(len(self.client("456").fetch_deadline_overview(horizon_days=400)), 4)
        with self.assertRaises(ScanPaused):
            self.scan()

    def test_unknown_account_and_incompatible_flags(self):
        self.c._base_html = "no username"
        with self.assertRaises(ValueError):
            self.scan()
        with self.assertRaises(ValueError):
            self.scan(refresh=True, resume=True)
        self.assertFalse(self.calls)
        self.assertFalse((self.root / "homework_cache").exists())

    def test_pause_during_course_discovery(self):
        with patch.object(self.c, "fetch_courses", side_effect=ScanPaused("需要验证")):
            with self.assertRaises(ScanPaused):
                self.scan()
        with self.assertRaises(ScanPaused):
            self.scan()
        self.assertFalse(self.calls)
        self.assertEqual(len(self.scan(resume=True)), 4)

    def test_brief_stops_before_notices(self):
        self.replies["menu1"] = (429, "", "")
        sc = {"lessons": [{"name": "课1"}]}
        with patch.object(server, "_client", return_value=self.c), \
                patch.object(schedule, "cached_schedule", return_value=sc), \
                patch.object(schedule, "next_lesson", return_value=None), \
                patch.object(schedule, "today_rows", return_value=[]):
            self.assertIn("已暂停", server.get_daily_brief())
            self.c.fetch_notices.assert_not_called()


if __name__ == "__main__":
    unittest.main()
