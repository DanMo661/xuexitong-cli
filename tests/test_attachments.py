"""只用合成题目和临时目录测试教师附件。"""

import asyncio
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from xuexitong_mcp import attachments, cli, questions, server


LINK = "https://d0.cldisk.com/download/example123?enc=secret"
PDF = b"%PDF-1.7\nsample\n%%EOF"
PAGE = f"""<div class="questionLi"><div class="aiAreaContent">
  <div class="qtContent">题干<a href="{LINK}" title="点击下载">模板.pdf</a>
    <iframe class="attach-iframe answer" filename="学生.pdf" src="{LINK}"></iframe>
    <iframe class="attach-iframe" filename="讲义.docx" objectid="secret"></iframe>
    <div hidden><a href="{LINK}">隐藏.pdf</a></div>
  </div>
  <div class="mark_answer"><span class="qtContent"><a href="{LINK}">学生.pdf</a></span></div>
  <div class="aiAreaFeedback"><span class="option-content"><a href="{LINK}">反馈.pdf</a></span></div>
  <div class="option-content"><a href="https://outside.invalid/download/a">参考.pdf</a></div>
</div></div>"""


class AttachmentsTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.client = Mock()
        self.client.ensure_login.return_value.ok = True
        self.client.session.headers = {"User-Agent": "test"}
        self.client.fetch_courses.return_value = [dict(name="示例课", courseid="123", clazzid="2")]
        self.client.fetch_homework.return_value = {"items": [
            dict(title="练习", status="未交", url="https://mooc1.chaoxing.com/mooc-ans/mooc2/work/task")]}
        detail = patch("requests.get")
        self.page = detail.start().return_value.__enter__.return_value
        self.addCleanup(detail.stop)
        self.page.status_code = 200
        self.page.text = PAGE
        download = patch("requests.Session")
        self.session = download.start().return_value.__enter__.return_value
        self.addCleanup(download.stop)
        self.response = self.session.get.return_value.__enter__.return_value
        self.response.status_code = 200
        self.response.headers = {"Content-Type": "application/pdf"}
        self.response.iter_content.return_value = [PDF]
        self.result, _ = questions.preview(self.client, "示例课", 1)
        self.ref = self.result["attachments"][0]["ref"]

    def save(self):
        return questions.preview(self.client, "示例课", 1, "练习", attachment_ref=self.ref, save_dir=self.root)[0]

    def test_listing(self):
        self.session.get.assert_not_called()
        items = self.result["attachments"]
        self.assertEqual([it["name"] for it in items], ["模板.pdf", "讲义.docx", "参考.pdf"])
        self.assertEqual([it["downloadable"] for it in items], [True, False, False])
        for token in ("secret", "https:", "学生", "反馈", "隐藏"):
            self.assertNotIn(token, str(self.result))

    def test_no_cookie_or_overwrite(self):
        original = self.root / "模板.pdf"
        original.write_bytes(b"original")
        self.page.text = PAGE.replace("secret", "changed-signature")
        out = self.save()["download"]
        self.assertEqual(out["name"], "模板 (1).pdf")
        self.assertEqual(Path(out["path"]).read_bytes(), PDF)
        self.assertEqual(original.read_bytes(), b"original")
        self.assertFalse(self.session.trust_env)
        self.assertFalse(self.session.get.call_args.kwargs["allow_redirects"])
        self.assertNotIn("cookies", self.session.get.call_args.kwargs)
        self.assertNotIn("Cookie", self.session.get.call_args.kwargs["headers"])

    def test_recheck(self):
        for replacement in ("other", "../example123", "x%2fexample123"):
            self.page.text = PAGE.replace("example123", replacement)
            with self.assertRaises(questions.PreviewError):
                self.save()
        self.page.text = PAGE
        self.client.fetch_courses.return_value[0]["clazzid"] = "3"
        with self.assertRaises(questions.PreviewError):
            self.save()
        with self.assertRaises(questions.PreviewError):
            questions.preview(self.client, "示例课", 1, "另一份", attachment_ref=self.ref, save_dir=self.root)
        self.session.get.assert_not_called()

    def test_bad_sources(self):
        for bad in ["http://d0.cldisk.com/download/file", "https://d0.cldisk.com.evil.invalid/download/a",
                    "https://user@d0.cldisk.com/download/a", "https://127.0.0.1/download/a",
                    "javascript:submit()", "https://d0.cldisk.com:8443/download/a"]:
            self.assertFalse(attachments._direct(bad))
        self.page.text = PAGE.replace("模板.pdf", "../../程序.exe")
        with self.assertRaises(questions.PreviewError):
            self.save()
        self.session.get.assert_not_called()

    def test_bad_response(self):
        for code, headers, body in [(301, {"Location": LINK}, PDF), (429, {}, PDF),
                                    (200, {"Content-Length": "9999"}, PDF),
                                    (200, {"Content-Type": "text/html"}, PDF),
                                    (200, {}, b"<html>"), (200, {"Content-Encoding": "gzip"}, PDF)]:
            self.response.status_code = code
            self.response.headers = headers
            self.response.iter_content.return_value = [body]
            with self.assertRaises(questions.PreviewError):
                self.save()
            self.assertFalse(list(self.root.iterdir()))
        self.assertEqual(self.session.get.call_count, 6)

    def test_size_limit(self):
        with patch.object(attachments, "_LIMIT", 5), self.assertRaises(questions.PreviewError):
            self.save()
        self.assertFalse(list(self.root.iterdir()))

    def test_cli(self):
        out = io.StringIO()
        with patch.object(cli, "_client", return_value=self.client), redirect_stdout(out):
            args = cli.build_parser().parse_args(["hw-questions", "示例课", "1", "--title", "练习",
                                                 "--attachment", self.ref, "--save-dir", str(self.root), "--json"])
            self.assertEqual(args.fn(args), 0)
        self.assertEqual(json.loads(out.getvalue())["download"]["bytes"], len(PDF))

    def test_mcp_dir(self):
        with patch.object(server, "_client", return_value=self.client), \
                patch.object(server, "_allowed_save_roots", return_value=[self.root.resolve()]):
            args = dict(course="示例课", index=1, title="练习", ref=self.ref, save_dir=str(self.root.parent))
            self.assertIn("允许范围", server.download_homework_attachment(**args))
            self.session.get.assert_not_called()
            args["save_dir"] = str(self.root)
            result = asyncio.run(server.mcp.call_tool("download_homework_attachment", args))
        blocks = getattr(result, "content", result)
        if isinstance(blocks, tuple):
            blocks = blocks[0]
        self.assertEqual(json.loads(blocks[0].text)["bytes"], len(PDF))

    def test_cleaned_title_roundtrip_and_param_order(self):
        self.client.fetch_homework.return_value = {"items": [
            dict(title="练习 https://evil.test/x", status="未交", url="https://mooc1.chaoxing.com/mooc-ans/mooc2/work/task")]}
        previewed, _ = questions.preview(self.client, "示例课", 1)
        ref = previewed["attachments"][0]["ref"]
        saved = questions.preview(self.client, "示例课", 1, previewed["title"],
                                  attachment_ref=ref, save_dir=self.root)[0]
        self.assertEqual(saved["download"]["bytes"], len(PDF))
        fake = Mock()
        fake.ensure_login.side_effect = AssertionError("非法参数不应触发登录")
        with patch.object(server, "_client", return_value=fake):
            self.assertIn("参数错误", server.download_homework_attachment("示例课", 0, "练习", ref, str(self.root)))
            self.assertIn("参数错误", server.download_homework_attachment("示例课", 1, "练习", "bad", str(self.root)))


if __name__ == "__main__":
    unittest.main()
