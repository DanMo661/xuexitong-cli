# -*- coding: utf-8 -*-
"""输出净化、敏感参数脱敏、写入目录边界与原子写盘单元测试。"""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from xuexitong_mcp import safety


class SafetyTest(unittest.TestCase):
    def test_clean_text_and_redact_error(self):
        raw = "标题\x00\x07\u202e内容\n第二行\t制表"
        cleaned = safety.clean_text(raw)
        self.assertEqual(cleaned, "标题内容\n第二行\t制表")
        self.assertEqual(safety.clean_text(None), "")

        err = RuntimeError(
            "GET https://mooc1.chaoxing.com/x?enc=AAA&stuenc=BBB&cpi=123&token=T1"
            "&p_auth_token=P1&encryptedId=E1&validate=V1&cookie=C1&password=PW\u202e\n详情"
        )
        msg = safety.fmt_error(err)
        self.assertNotIn("\n", msg)
        self.assertNotIn("\u202e", msg)
        for secret in ("AAA", "BBB", "123", "T1", "P1", "E1", "V1", "C1", "PW"):
            self.assertNotIn(secret, msg)
        for key in ("enc", "stuenc", "cpi", "token", "p_auth_token", "encryptedId", "validate", "cookie", "password"):
            self.assertIn(f"{key}=[已省略]", msg)

        self.assertEqual(safety.fmt_error(RuntimeError("")), "RuntimeError")

    def test_allowed_roots_and_validate_save_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            root_a = Path(tmp) / "a"
            root_b = Path(tmp) / "b"
            outside = Path(tmp) / "outside"
            for d in (root_a, root_b, outside):
                d.mkdir()
            env_val = os.pathsep.join([str(root_a), str(root_b)])
            with patch.dict(os.environ, {"XXT_ALLOW_DIRS": env_val}, clear=False):
                roots = safety.allowed_save_roots()
                self.assertEqual(roots, [root_a.resolve(), root_b.resolve()])
                self.assertEqual(safety.validate_save_dir(str(root_a)), root_a.resolve())
                self.assertEqual(safety.validate_save_dir(str(root_b / "sub")), (root_b / "sub").resolve())

                for bad in ("", "relative/path", str(outside), str(root_a / ".ssh"),
                            str(root_a / ".GIT"), str(root_a / "Start Menu"), str(root_a / "Startup")):
                    with self.assertRaises(ValueError):
                        safety.validate_save_dir(bad)

            # 显式传入 roots 覆盖环境变量
            self.assertEqual(
                safety.validate_save_dir(str(outside), roots=[outside.resolve()]),
                outside.resolve(),
            )

    def test_safe_write_text_atomic_and_symlink_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "nested"
            written = safety.safe_write_text(target, "cal.ics", "BEGIN:VCALENDAR\r\nEND:VCALENDAR", suffix=".ics")
            self.assertEqual(written, target / "cal.ics")
            self.assertEqual(written.read_bytes(), b"BEGIN:VCALENDAR\r\nEND:VCALENDAR")
            self.assertEqual(list(target.glob(".tmp_*")), [])

            # 覆盖已有普通文件保持原子性
            safety.safe_write_text(target, "cal.ics", "UPDATED", suffix=".ics")
            self.assertEqual(written.read_text(encoding="utf-8"), "UPDATED")

            # 目标为符号链接时必须拒绝覆盖
            with patch("xuexitong_mcp.safety.os.path.islink", return_value=True):
                with self.assertRaisesRegex(ValueError, "符号链接"):
                    safety.safe_write_text(target, "cal.ics", "BAD", suffix=".ics")
            self.assertEqual(written.read_text(encoding="utf-8"), "UPDATED")

            # 替换阶段抛错时必须清理临时文件
            with patch("xuexitong_mcp.safety.os.replace", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    safety.safe_write_text(target, "cal.ics", "FAIL", suffix=".ics")
            self.assertEqual(list(target.glob(".tmp_*")), [])


if __name__ == "__main__":
    unittest.main()
