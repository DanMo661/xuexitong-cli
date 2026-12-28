# -*- coding: utf-8 -*-
"""输出净化、异常脱敏、写入目录边界校验与原子文本落盘安全层。"""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path

SENSITIVE_PARAM_RE = re.compile(
    r"(?i)(\b(?:enc|stuenc|cpi|token|cookie|password|p_auth_token|encryptedId|validate)=)[^&\s\"']+"
)
CTRL_BIDI_RE = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]"
)
BLOCKED_SUBDIRS = frozenset({".ssh", ".gnupg", ".git", "startup", "start menu"})


def clean_text(value) -> str:
    """剥离不可见控制字符与双向覆盖符，保留正常换行与制表符。"""
    return CTRL_BIDI_RE.sub("", str(value or ""))


def redact_sensitive(text: str) -> str:
    """将文本中的敏感查询参数值替换为已省略标记。"""
    return SENSITIVE_PARAM_RE.sub(r"\1[已省略]", text)


def fmt_error(exc: Exception) -> str:
    """把异常压成单行短消息，清理控制字符并脱敏敏感参数。"""
    msg = clean_text(" ".join(str(exc).split())) or exc.__class__.__name__
    return redact_sensitive(msg)


def allowed_save_roots() -> list[Path]:
    """返回允许写入的根目录列表，优先读取环境变量 XXT_ALLOW_DIRS。"""
    env_dirs = os.environ.get("XXT_ALLOW_DIRS", "").strip()
    if env_dirs:
        return [
            Path(os.path.expanduser(d.strip())).resolve()
            for d in env_dirs.split(os.pathsep)
            if d.strip()
        ]
    from .client import resolve_data_dir

    home = Path.home()
    return [
        resolve_data_dir().resolve(),
        (home / "Downloads").resolve(),
        (home / "Documents").resolve(),
        (home / "Desktop").resolve(),
    ]


def validate_save_dir(save_dir: str, *, roots: list[Path] | None = None) -> Path:
    """校验写入目录必须为绝对路径、落在允许根目录内且避开敏感子目录。"""
    raw = str(save_dir or "").strip()
    if not raw:
        raise ValueError("save_dir 不能为空（须为绝对路径）")
    p = Path(os.path.expanduser(raw))
    if not p.is_absolute():
        raise ValueError("save_dir 必须是绝对路径")
    resolved = p.resolve()
    allow_roots = allowed_save_roots() if roots is None else roots
    matched_root = next((r for r in allow_roots if resolved.is_relative_to(r)), None)
    if matched_root is None:
        hint = "；".join(str(r) for r in allow_roots)
        raise ValueError(
            f"出于安全限制，MCP 写入目录必须位于允许范围内（{hint}），"
            "如需自定义请设置环境变量 XXT_ALLOW_DIRS"
        )
    rel_parts = {part.lower() for part in resolved.relative_to(matched_root).parts}
    blocked = rel_parts & BLOCKED_SUBDIRS
    if blocked:
        raise ValueError(f"拒绝写入敏感子目录：{', '.join(sorted(blocked))}")
    return resolved


def safe_write_text(
    target_dir: Path,
    filename: str,
    content: str,
    *,
    suffix: str = ".tmp",
) -> Path:
    """拒绝符号链接覆盖，通过同目录临时文件原子替换写入 UTF-8 文本。"""
    tmp_path = None
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        path = target_dir / filename
        if os.path.islink(path):
            raise ValueError("目标路径为符号链接，已拒绝覆盖")
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            newline="",
            dir=target_dir,
            prefix=".tmp_",
            suffix=suffix,
            delete=False,
        ) as f:
            tmp_path = f.name
            f.write(content)
            f.flush()
        os.replace(tmp_path, path)
        tmp_path = None
        return path
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
