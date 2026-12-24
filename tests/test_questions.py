"""作业预览的离线回归，用合成页面，禁止真实请求。"""

import asyncio
import base64
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from xuexitong_mcp import cli, questions, server

TASK = "https://mooc1.chaoxing.com/mooc-ans/mooc2/work/task?enc=private"
ID = "0123456789abcdef" * 2
URL = f"https://p.ananas.chaoxing.com/star3/origin/{ID}.png"
NEW = f"/star4/{ID}/origin.png"
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")
PAGE = f"""
<div style="display: none"><div class="verify-mask">请完成验证</div></div>
<div class="questionLi"><div class="aiArea"><div class="aiAreaContent">
<div class="mark_answer"><div><span class="qtContent">private<img src="{URL}"></span></div></div>
<h3 class="mark_name"><span class="qtContent">读图<img data-original="{URL}">
<span hidden>private</span><script>private</script></span></h3>
<div class="option-content">选项</div>
<div class="work-ai-feedback-fallback"><span class="option-content">private</span></div>
<div contenteditable="true">private</div><div class="stuAnswerContent">private</div>
</div></div></div>"""


class QuestionsTest(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.client.session.headers = {"User-Agent": "test"}
        self.client.fetch_courses.return_value = [{"name": "测试课", "clazzid": 1}]
        self.entry = {"url": TASK, "title": "练习", "status": "未交"}
        self.client.fetch_homework.return_value = {"items": [self.entry]}
        self.client.ensure_login.return_value.ok = True
        detail = patch("requests.get")
        self.get = detail.start()
        self.addCleanup(detail.stop)
        self.page = self.get.return_value.__enter__.return_value
        self.page.status_code = 200
        self.page.text = PAGE
        resource = patch("requests.Session")
        self.session = resource.start()
        self.addCleanup(resource.stop)
        self.fetch = self.session.return_value.__enter__.return_value.get

    def test_preview(self):
        result, images = questions.preview(self.client, "测试课", 1)
        self.assertEqual(result["items"], [{"number": 1, "stem": "读图 [图1]", "options": ["选项"]}])
        self.assertEqual(result["imageCount"], 1)
        self.assertNotIn("private", str(result))
        self.assertNotIn(URL, str(result))
        self.assertFalse(images)
        self.fetch.assert_not_called()
        self.assertFalse(self.get.call_args.kwargs["allow_redirects"])

    def test_target(self):
        for args in [(0,), (2,), (1, "错误标题")]:
            with self.assertRaises(questions.PreviewError):
                questions.preview(self.client, "测试课", *args)
        for url in (TASK.replace("task", "dowork"), TASK.replace("mooc1", "outside"),
                    TASK.replace("task", "redo"), TASK.replace("https:", "http:")):
            self.entry["url"] = url
            with self.assertRaises(questions.PreviewError):
                questions.preview(self.client, "测试课", 1)
        self.get.assert_not_called()

    def test_same_name_and_missing_stem(self):
        self.client.fetch_courses.return_value.append({"name": "测试课", "clazzid": 2})
        with self.assertRaises(questions.PreviewError):
            questions.preview(self.client, "测试课", 1)
        self.get.assert_not_called()
        self.page.text = '<a href="/dowork">开始作答</a>'
        result, images = questions.preview(self.client, "测试课", 1, clazzid="2")
        self.assertTrue(result["warning"])
        self.assertFalse(result["items"])
        self.assertFalse(images)
        self.get.assert_called_once()

    def test_image_count_limit(self):
        self.page.text = PAGE * 13
        self.fetch.side_effect = [self.response() for _ in range(12)]
        result, images = questions.preview(self.client, "测试课", 1, include_images=True)
        self.assertEqual(len(images), 12)
        self.assertTrue(result["stopped"])
        self.assertEqual(self.fetch.call_count, 12)

    def test_verification(self):
        for status, html in [(302, PAGE), (429, PAGE), (403, PAGE),
                             (200, '<div class="verify-mask"></div>' + PAGE),
                             (200, '请完成<span>人机</span>验证' + PAGE)]:
            self.get.reset_mock()
            self.page.status_code, self.page.text = status, html
            with self.assertRaises(questions.PreviewError):
                questions.preview(self.client, "测试课", 1, include_images=True)
            self.get.assert_called_once()
        self.fetch.assert_not_called()

    def response(self, status=200, location=NEW, data=PNG):
        r = Mock(status_code=status, headers={"Location": location, "Content-Type": "image/png"})
        r.iter_content.return_value = [data]
        ctx = Mock()
        ctx.__enter__ = Mock(return_value=r)
        ctx.__exit__ = Mock(return_value=False)
        return ctx

    def test_static_redirect(self):
        self.fetch.side_effect = [self.response(301), self.response()]
        self.assertEqual(questions.read_picture(URL, 1000), ("png", PNG))
        self.assertEqual(self.fetch.call_count, 2)
        for call in self.fetch.call_args_list:
            self.assertNotIn("cookies", call.kwargs)
            self.assertNotIn("Cookie", call.kwargs["headers"])
            self.assertFalse(call.kwargs["allow_redirects"])

    def test_redirect_rejections(self):
        for bad in ("//outside.invalid" + NEW, NEW.replace(ID, "a" * 32), "/captcha", URL,
                    URL.replace("https:", "http:"), NEW + "?captcha=1"):
            self.fetch.reset_mock()
            self.fetch.side_effect = [self.response(301, bad)]
            with self.assertRaises(questions.PreviewError):
                questions.read_picture(URL, 1000)
            self.fetch.assert_called_once()
        self.fetch.side_effect = [self.response(301), self.response(301)]
        with self.assertRaises(questions.PreviewError):
            questions.read_picture(URL, 1000)

    def test_partial(self):
        self.page.text = PAGE * 2
        for bad in (self.response(429), self.response(data=b"not png"), self.response(data=PNG[:-1]),
                    self.response(data=b"x" * (3 * 1024 * 1024 + 1))):
            self.fetch.reset_mock()
            self.fetch.side_effect = [bad]
            result, images = questions.preview(self.client, "测试课", 1, include_images=True)
            self.assertTrue(result["stopped"])
            self.assertEqual(len(result["items"]), 2)
            self.assertFalse(images)
            self.fetch.assert_called_once()

    def test_cli(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(cli, "_client", return_value=self.client):
            self.fetch.side_effect = [self.response()]
            original = Path(directory) / "question-1.png"
            original.write_bytes(b"original")
            buf = io.StringIO()
            args = cli.build_parser().parse_args(["hw-questions", "测试课", "1", "--images", directory, "--json"])
            with redirect_stdout(buf):
                self.assertEqual(args.fn(args), 0)
            self.assertEqual(original.read_bytes(), b"original")
            self.assertEqual(Path(json.loads(buf.getvalue())["files"][0]).read_bytes(), PNG)

    def test_mcp(self):
        self.entry["status"] = "待批阅"
        self.fetch.side_effect = [self.response()]
        with patch.object(server, "_client", return_value=self.client):
            args = dict(course="测试课", index=1, title="练习", include_images=True)
            result = asyncio.run(server.mcp.call_tool("get_homework_questions", args))
        blocks = getattr(result, "content", result)
        self.assertEqual([b.type for b in blocks], ["text", "image"])
        self.assertNotIn("private", blocks[0].text)
        self.assertEqual(base64.b64decode(blocks[1].data), PNG)

    def test_view_redirect_allowed_and_dowork_rejected(self):
        view_url = TASK.replace("/task", "/view")
        r302 = Mock(status_code=302, headers={"Location": view_url})
        ctx302 = Mock()
        ctx302.__enter__ = Mock(return_value=r302)
        ctx302.__exit__ = Mock(return_value=False)
        r200 = Mock(status_code=200, text=PAGE, headers={})
        ctx200 = Mock()
        ctx200.__enter__ = Mock(return_value=r200)
        ctx200.__exit__ = Mock(return_value=False)
        self.get.side_effect = [ctx302, ctx200]
        result, _ = questions.preview(self.client, "测试课", 1)
        self.assertEqual(len(result["items"]), 1)
        self.assertEqual(self.get.call_count, 2)

        # 跳向 /dowork 仍必须拒绝
        r_bad = Mock(status_code=302, headers={"Location": TASK.replace("/task", "/dowork")})
        ctx_bad = Mock()
        ctx_bad.__enter__ = Mock(return_value=r_bad)
        ctx_bad.__exit__ = Mock(return_value=False)
        self.get.reset_mock()
        self.get.side_effect = [ctx_bad]
        with self.assertRaises(questions.PreviewError):
            questions.preview(self.client, "测试课", 1)
        self.get.assert_called_once()

    def test_clazzid_only_lookup(self):
        result, _ = questions.preview(self.client, "", 1, clazzid="1")
        self.assertEqual(len(result["items"]), 1)


if __name__ == "__main__":
    unittest.main()
