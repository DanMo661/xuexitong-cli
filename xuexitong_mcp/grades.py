"""单课作业成绩。只取作业页头的总分，不读取学生答案或推算课程总评。"""

import re
import time
from copy import copy
from decimal import Decimal, ROUND_HALF_UP

import requests

from .homework_scan import _DETAIL, _guard, ScanPaused
from .questions import clean, visible_page

_NUMBER = r"([0-9]{1,6}(?:\.[0-9]{1,6})?)"


class GradeError(Exception):
    """可向用户展示的查询错误。"""


class GradePaused(GradeError):
    """列表查询被验证或限流中断。"""


def marks(html):
    """页头缺失或分数不明确时返回未知，不能误取单题得分。"""
    page = visible_page(html)
    headers = page.select(".detailsHead")
    if len(headers) != 1:
        return None, None
    head = headers[0]
    for node in head.select(".mark_title, .questionLi, .question-item, .mark_answer, .analysis"):
        node.decompose()
    text = head.get_text(" ", strip=True)
    full = re.search(r"满分\s*[:：]\s*" + _NUMBER + r"(?![\d.])", text)
    fields = head.select(".resultNum")
    if fields:
        score = (re.fullmatch(r"(?:得分\s*[:：]?\s*)?" + _NUMBER + r"\s*分?",
                              fields[0].get_text(" ", strip=True)) if len(fields) == 1 else None)
    else:
        score = re.search(r"(?:智能分析|得分|成绩)\s*[:：]?\s*" + _NUMBER + r"\s*分", text)
    return Decimal(score[1]) if score else None, Decimal(full[1]) if full else None


def _rate(points, maximum):
    return float((points * 100 / maximum).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _select(reader, course, clazzid):
    course, clazzid = course.strip(), clazzid.strip()
    if not course and not clazzid:
        raise GradeError("请提供课名或班号。")
    rows = [c for c in reader.fetch_courses() if course in c["name"]
            and (not clazzid or str(c["clazzid"]) == clazzid)]
    rows = [c for c in rows if c["name"] == course] or rows
    if len(rows) != 1:
        raise GradeError("无法唯一定位课程，请核对完整课名或指定 clazzid。")
    return rows[0]


def overview(client, course, clazzid="", offset=0, limit=20):
    """按列表顺序分批读取可能已批阅的作业，汇总仅覆盖本页可核实的分数。"""
    if offset < 0 or not 1 <= limit <= 30:
        raise GradeError("offset 必须非负，limit 须为 1 到 30。")
    reader = copy(client)
    with requests.Session() as session:
        session.headers.update(client.session.headers)
        session.cookies.update(client.session.cookies)
        session.hooks["response"].append(_guard)
        reader.session = session
        reader._hw_cache = {}
        try:
            selected = _select(reader, course, clazzid)
            entries = reader.fetch_homework(selected, refresh=True)["items"]
        except ScanPaused as exc:
            raise GradePaused(exc.reason + "，已停止，请勿自动重试。") from None
        candidates = [it for it in entries if it["status"].strip() in ("已批阅", "已批改", "已完成")]
        items = []
        stopped = None
        attempts = counted = 0
        earned = possible = Decimal(0)
        for entry in candidates[offset:offset + limit]:
            row = {"index": entry["index"], "title": clean(entry["title"]), "status": entry["status"],
                   "score": None, "fullScore": None, "ratePercent": None}
            items.append(row)
            if not _DETAIL.fullmatch(entry["url"]):
                row["reason"] = "无只读详情入口"
                continue
            if attempts:
                time.sleep(0.8)
            attempts += 1
            try:
                score, maximum = marks(reader.get(entry["url"]).text)
            except ScanPaused as exc:
                stopped = exc.reason + "，已停止，请勿自动重试。"
                row["reason"] = "查询中断"
                break
            except (requests.RequestException, ValueError):
                row["reason"] = "未能核实详情"
                continue
            row["score"] = float(score) if score is not None else None
            row["fullScore"] = float(maximum) if maximum is not None else None
            if score is None or maximum is None or maximum <= 0 or score > maximum:
                row["reason"] = "分数未公布、缺失或超出范围，未计入"
                continue
            counted += 1
            earned += score
            possible += maximum
            row["ratePercent"] = _rate(score, maximum)
        end = offset + len(items)
        return {"course": clean(selected["name"]), "candidateCount": len(candidates),
                "offset": offset, "items": items, "stopped": stopped,
                "nextOffset": end if not stopped and end < len(candidates) else None,
                "complete": not stopped and offset == 0 and counted == len(candidates),
                "pageSummary": {"counted": counted, "excluded": len(items) - counted,
                                "score": float(earned) if counted else None,
                                "fullScore": float(possible) if counted else None,
                                "ratePercent": _rate(earned, possible) if counted else None},
                "note": "仅汇总本页可核实的作业，得分率为实得分合计除以满分合计，不代表课程总评。"}
