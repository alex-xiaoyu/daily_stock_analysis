# -*- coding: utf-8 -*-
"""短线日复盘结构化上下文（供 Web 小助手读取，优于只看 md 摘要）。"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

_REPO = Path(__file__).resolve().parents[2]
_REVIEW_DATA = _REPO / "data" / "short_term_review"
_SCORES = _REPO / "data" / "short_term_scores"
_REPORTS = _REPO / "reports"


def _latest_review_md() -> Optional[Path]:
    paths = sorted(_REPORTS.glob("short_term_review_*.md"))
    return paths[-1] if paths else None


def _extract_llm_md(md: str) -> str:
    if "## LLM" not in md:
        return md[:12000]
    start = md.find("## LLM")
    end = md.find("\n---\n", start + 10)
    chunk = md[start:end] if end > start else md[start:]
    return chunk.strip()[:12000]


def _bar_date_from_md(md: str) -> Optional[str]:
    m = re.search(r"技术面基准日[：:]\s*(\d{4}-\d{2}-\d{2})", md)
    return m.group(1) if m else None


def build_short_term_review_context(
    bar_date: Optional[str] = None,
) -> Dict[str, Any]:
    """
    组装 CLI 日复盘全量底稿（json + 评分 + 报告 LLM 段），供小助手「思考」而非复读。
    """
    md_path = _latest_review_md()
    md_bar = None
    report_file = None
    if md_path and md_path.is_file():
        report_file = md_path.name
        md_text = md_path.read_text(encoding="utf-8")
        md_bar = _bar_date_from_md(md_text)

    effective_bar = (bar_date or md_bar or "").strip()
    if not effective_bar and md_path:
        effective_bar = md_path.stem.replace("short_term_review_", "")
        if len(effective_bar) == 8 and effective_bar.isdigit():
            effective_bar = f"{effective_bar[:4]}-{effective_bar[4:6]}-{effective_bar[6:8]}"

    payload: Dict[str, Any] = {
        "status": "ok",
        "bar_date": effective_bar or None,
        "report_file": report_file,
        "llm_excerpt": "",
        "do_not_copy_recommendations": True,
        "json_path": None,
        "scores_path": None,
        "emotion": None,
        "recommendation_constraints": None,
        "strategy_adjustments": None,
        "top_scores": [],
        "market_llm_structured": None,
        "note": (
            "CLI 归档底稿：仅可读情绪/约束/评分宇宙；"
            "小助手须独立生成推荐，禁止复制 llm_excerpt 或 md 票池。"
        ),
    }

    if not effective_bar:
        payload["status"] = "missing_bar_date"
        payload["error"] = "无 bar_date；请先运行 python main.py --short-term-review"
        return payload

    json_path = _REVIEW_DATA / f"{effective_bar}.json"
    if json_path.is_file():
        try:
            data = json.loads(json_path.read_text(encoding="utf-8"))
            payload["json_path"] = str(json_path.relative_to(_REPO))
            payload["emotion"] = data.get("emotion")
            payload["market_llm_structured"] = data.get("market_llm")
            payload["hot_stocks"] = (data.get("hot_stocks") or [])[:20]
            scores_raw = data.get("scores") or []
            top = sorted(
                scores_raw,
                key=lambda x: float(x.get("total_score") or 0),
                reverse=True,
            )[:15]
            payload["top_scores"] = [
                {
                    "code": s.get("code"),
                    "name": s.get("name"),
                    "total_score": s.get("total_score"),
                    "tier": s.get("tier"),
                    "source": s.get("source"),
                    "candidate_type_label": s.get("candidate_type_label"),
                }
                for s in top
            ]
        except (OSError, json.JSONDecodeError) as exc:
            payload["json_warning"] = str(exc)
    else:
        payload["status"] = "partial"
        payload["missing_json"] = str(json_path.relative_to(_REPO))

    scores_path = _SCORES / f"{effective_bar}.json"
    if scores_path.is_file():
        payload["scores_path"] = str(scores_path.relative_to(_REPO))
        try:
            sc = json.loads(scores_path.read_text(encoding="utf-8"))
            if isinstance(sc, dict) and not payload["top_scores"]:
                rows = sc.get("scores") or sc.get("items") or []
                if isinstance(rows, list):
                    payload["top_scores"] = rows[:15]
        except (OSError, json.JSONDecodeError):
            pass

    if payload["status"] == "ok" and not json_path.is_file():
        payload["status"] = "partial"
        payload["missing_json"] = str(json_path.relative_to(_REPO))

    return payload
