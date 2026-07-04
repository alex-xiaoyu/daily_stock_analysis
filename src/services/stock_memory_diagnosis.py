# -*- coding: utf-8 -*-
"""跟踪复盘：预测偏差错因（程序生成 + 从 Agent 报告抽取）。"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from src.services.stock_memory_evaluation import (
    VERDICT_BASELINE,
    VERDICT_CORRECT,
    VERDICT_FALSE_NEGATIVE,
    VERDICT_FALSE_POSITIVE,
    VERDICT_PARTIAL,
    VERDICT_UNKNOWN,
    VERDICT_WRONG,
    verdict_label,
)

_DIAGNOSIS_VERDICTS = frozenset(
    {
        VERDICT_WRONG,
        VERDICT_PARTIAL,
        VERDICT_FALSE_NEGATIVE,
        VERDICT_FALSE_POSITIVE,
    }
)

_DIRECTION_CN = {"up": "看多", "down": "看空", "flat": "观望/震荡"}


def needs_error_diagnosis(verdict: Optional[str]) -> bool:
    return str(verdict or "") in _DIAGNOSIS_VERDICTS


def extract_diagnosis_from_reflection(markdown: str) -> List[Dict[str, str]]:
    """从反思 Agent Markdown 抽取「错因诊断」条目。"""
    if not markdown or not markdown.strip():
        return []
    text = markdown.strip()
    m = re.search(
        r"##\s*4[\.、\s]*错因诊断[^\n]*\n(.*?)(?=\n##\s*5|\n##\s*6|\Z)",
        text,
        re.DOTALL | re.IGNORECASE,
    )
    if not m:
        return []
    block = m.group(1).strip()
    items: List[Dict[str, str]] = []
    for row in re.finditer(
        r"\|\s*\d+\s*\|\s*([^|]+)\|\s*([^|]+)\|",
        block,
    ):
        title = row.group(1).strip()
        detail = row.group(2).strip()
        if title and detail and title != "诊断":
            items.append({"title": title[:80], "detail": detail[:400]})
    if items:
        return items
    for line in block.splitlines():
        line = line.strip()
        if not line or line.startswith("|--"):
            continue
        line = re.sub(r"^[-*•]\s*", "", line)
        line = re.sub(r"^\d+[\.、]\s*", "", line)
        if len(line) < 8:
            continue
        if "：" in line:
            title, _, detail = line.partition("：")
            items.append({"title": title.strip()[:80], "detail": detail.strip()[:400]})
        else:
            items.append({"title": "错因", "detail": line[:400]})
        if len(items) >= 5:
            break
    return items


def build_programmatic_diagnosis(
    facts: Dict[str, Any],
    eval_result: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, str]]:
    """
    不依赖 LLM 的错因说明（预测方向 vs 实际涨跌 + 盘中结构）。
    """
    ev = eval_result or facts.get("evaluation")
    if not isinstance(ev, dict):
        ev = {}
    verdict = str(facts.get("system_verdict") or ev.get("verdict") or "")
    if verdict == VERDICT_BASELINE:
        return [
            {
                "title": "无法诊断预测偏差",
                "detail": (
                    "跟踪池尚无「上一交易日」对应的全量分析报告（无 next_day_action/操作建议）。"
                    "请先在首页对该股跑一次分析，次日再执行跟踪复盘，才能对比「昨日预测 vs 今日涨跌」。"
                ),
            }
        ]
    if verdict == VERDICT_UNKNOWN:
        return [
            {
                "title": "数据不足",
                "detail": "有昨日预测文本但拉不到可对齐的今日涨跌幅，无法判断预测为何偏离。",
            }
        ]
    if verdict == VERDICT_CORRECT:
        return [
            {
                "title": "预测与盘面一致",
                "detail": "机器判定方向与今日涨跌一致，无需错因诊断。",
            }
        ]
    if not needs_error_diagnosis(verdict):
        return []

    items: List[Dict[str, str]] = []
    direction = str(ev.get("direction_expected") or facts.get("system_direction_expected") or "")
    today_pct = ev.get("today_pct", facts.get("today_pct"))
    band = float(ev.get("band_pct") or facts.get("band_pct") or 1.5)
    pred = str(ev.get("prediction_text") or "").strip()
    if not pred:
        parts = [
            str(facts.get("yesterday_next_day_action") or ""),
            str(facts.get("yesterday_operation_advice") or ""),
            str(facts.get("yesterday_trend_prediction") or ""),
        ]
        pred = " ".join(p for p in parts if p).strip()

    dir_cn = _DIRECTION_CN.get(direction, direction or "未知")
    vlabel = str(facts.get("system_verdict_label") or verdict_label(verdict))
    if today_pct is not None:
        items.append(
            {
                "title": "方向与涨跌背离",
                "detail": (
                    f"昨日预测倾向「{dir_cn}」，今日实际 {float(today_pct):+.2f}%"
                    f"（中性带 ±{band}%），机器结论：{vlabel}。"
                ),
            }
        )
    elif pred:
        items.append(
            {
                "title": "方向推断",
                "detail": f"从预测文本推断为「{dir_cn}」，但缺少今日涨跌对比。",
            }
        )

    if pred:
        snippet = pred if len(pred) <= 120 else pred[:120] + "…"
        items.append(
            {
                "title": "昨日预测原文",
                "detail": snippet,
            }
        )

    rc = facts.get("reflection_context")
    if isinstance(rc, dict):
        intra = rc.get("intraday_session")
        if isinstance(intra, dict):
            pattern = intra.get("intraday_pattern")
            amp = intra.get("amplitude_pct")
            close = intra.get("close")
            if pattern:
                items.append(
                    {
                        "title": "盘中结构",
                        "detail": (
                            f"形态：{pattern}；收盘 {close}；振幅 {amp}%"
                            "。若预测偏保守/激进，常与冲高回落或低开高走有关。"
                        ),
                    }
                )
        ma = rc.get("ma_relation")
        if isinstance(ma, dict):
            above = ma.get("close_above_ma5")
            bias = ma.get("bias_ma5_pct")
            if above is not None:
                items.append(
                    {
                        "title": "均线结构",
                        "detail": (
                            f"收盘{'站上' if above else '跌破'} MA5"
                            f"{f'，乖离 MA5 {bias}%' if bias is not None else ''}。"
                            "预测若未考虑均线突破/跌破，易产生偏差。"
                        ),
                    }
                )

    if verdict == VERDICT_FALSE_NEGATIVE:
        items.append(
            {
                "title": "典型错因（踏空）",
                "detail": "预测偏观望/谨慎，但今日大涨超出中性带，属于踏空或低估强度。",
            }
        )
    elif verdict == VERDICT_FALSE_POSITIVE:
        items.append(
            {
                "title": "典型错因（看错）",
                "detail": "预测偏多，但今日大跌超出中性带，可能高估趋势或忽略利空/抛压。",
            }
        )
    elif verdict == VERDICT_PARTIAL:
        items.append(
            {
                "title": "典型错因（部分正确）",
                "detail": (
                    "预测大方向未完全错，但幅度/节奏与盘面不一致"
                    "（如只看震荡却走出趋势、或操作建议与收盘涨跌不符）。"
                ),
            }
        )

    return items[:6]


def merge_diagnosis_into_facts(
    facts: Dict[str, Any],
    llm_section: str = "",
    *,
    eval_result: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """写入 facts['error_diagnosis']，供 Web 与 review_log 使用。"""
    out = dict(facts)
    ev = eval_result or out.get("evaluation")
    verdict = str(out.get("system_verdict") or (ev or {}).get("verdict") or "")

    from_agent = extract_diagnosis_from_reflection(llm_section)
    programmatic = build_programmatic_diagnosis(out, ev if isinstance(ev, dict) else None)

    if from_agent:
        out["error_diagnosis"] = from_agent
        out["error_diagnosis_source"] = "reflection_agent"
    elif programmatic:
        out["error_diagnosis"] = programmatic
        out["error_diagnosis_source"] = (
            "program" if verdict != VERDICT_CORRECT else "program_ok"
        )
    else:
        out["error_diagnosis"] = []
        out["error_diagnosis_source"] = "none"

    lines = [f"{d.get('title', '')}：{d.get('detail', '')}" for d in out["error_diagnosis"]]
    out["error_diagnosis_text"] = "\n".join(lines)[:1200]
    return out
