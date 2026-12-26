"""手选本学期课程。只保存课程和班级编号，不修改学校课表。"""

import hashlib
import json
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path


def key(course: dict) -> str:
    """同一课程的不同班级分别选择，不依赖课名、排序或临时签名。"""
    return f"{course['courseid']}/{course['clazzid']}"


@dataclass(frozen=True)
class ManualTerm:
    keys: frozenset[str]

    def select(self, courses: list[dict], keyword: str = "") -> list[dict]:
        """逐课请求前核实完整名单，失效时不扩展到历史课程。"""
        rows = [c for c in courses if key(c) in self.keys]
        if len(rows) != len(self.keys) or {key(c) for c in rows} != self.keys:
            raise ValueError("手选课程已失效或重复，请重新查看名单并设置，或清空名单。")
        if keyword:
            rows = [c for c in rows if keyword.casefold() in c["name"].casefold()]
            if not rows:
                raise ValueError("手选名单中没有匹配的课程。")
        # 进度看板按名称合并。仅手选同名班级需要区分显示。
        names = Counter(c["name"] for c in rows)
        return [dict(c, name=f"{c['name']}〔{c['clazzid']}〕") if names[c["name"]] > 1 else c
                for c in rows]


def filter_courses(courses, scope, keyword=""):
    """手选名单精确匹配，保留原课表的双向包含匹配和空集语义。"""
    if isinstance(scope, ManualTerm):
        return scope.select(courses, keyword)
    if scope is None:
        return courses
    return [c for c in courses if any(n in c["name"] or c["name"] in n for n in scope)]


def _path(client) -> Path:
    """复用登录探测的账号标识，按账号分文件，不读取额外的课表或个人资料。"""
    from .client import URL_BASE
    base = getattr(client, "_base_html", None)
    if not base:
        base = client.get(URL_BASE).text
        client._base_html = base
    uid = re.search(r"\b(?:var|let|const)\s+uid\s*=\s*['\"]?(\d+)\b", base)
    if not uid or int(uid[1]) == 0:
        raise ValueError("无法确认当前账号，已停止读取或更改手选名单。")
    account = hashlib.sha256(uid[1].encode()).hexdigest()
    return Path(client.config_dir) / "term_courses" / (account + ".json")


def _load(path: Path) -> ManualTerm | None:
    """损坏的配置不能当作未设置，否则可能意外扩大查询范围。"""
    try:
        keys = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except ValueError:
        keys = None
    if not isinstance(keys, list) or not keys or not all(
            isinstance(k, str) and re.fullmatch(r"[0-9]+/[0-9]+", k) for k in keys):
        raise ValueError("手选名单格式异常，请先清空再重新设置。")
    return ManualTerm(frozenset(keys))


def load(client) -> ManualTerm | None:
    """未使用手选功能的用户不增加网络请求。"""
    if not (Path(client.config_dir) / "term_courses").exists():
        return None
    return _load(_path(client))


def manage(client, action: str, indices=None) -> dict:
    """列出、替换或清空当前账号名单；按最近一次列出的顺序核对序号。"""
    from .client import atomic_write_json
    path = _path(client)
    order = path.with_suffix(".order")
    if action == "clear":
        path.unlink(missing_ok=True)
        order.unlink(missing_ok=True)
        return {"source": "default", "message": "已清空手选名单，恢复默认筛选。"}
    if action not in ("list", "set"):
        raise ValueError("无法识别的名单操作。")
    courses = client.fetch_courses(refresh=True)
    ids = [key(c) for c in courses]
    if len(set(ids)) != len(ids) or any(not re.fullmatch(r"[0-9]+/[0-9]+", k) for k in ids):
        raise ValueError("课程与班级编号重复或无效，无法安全选择。")
    fingerprint = hashlib.sha256(",".join(ids).encode()).hexdigest()
    if action == "set":
        if not indices or any(type(i) is not int or not 1 <= i <= len(ids) for i in indices):
            raise ValueError("请使用名单中从 1 开始的有效序号。")
        if not order.exists() or json.loads(order.read_text(encoding="utf-8")) != fingerprint:
            raise ValueError("尚未列出课程或顺序已变，请先重新查看名单并核对序号。")
        selected = sorted({ids[i - 1] for i in indices})
        atomic_write_json(path, selected)
        manual = ManualTerm(frozenset(selected))
    else:
        manual = _load(path)
        atomic_write_json(order, fingerprint)
    chosen = manual.keys if manual else frozenset()
    return {"source": "manual" if manual else "default",
            "missing": len(chosen.difference(ids)),
            "courses": [{"index": i, "name": c["name"], "teacher": c.get("teacher", ""),
                         "clazzid": c["clazzid"], "courseid": c["courseid"],
                         "selected": key(c) in chosen}
                        for i, c in enumerate(courses, 1) if action == "list" or key(c) in chosen]}
