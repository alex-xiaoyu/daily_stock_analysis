# -*- coding: utf-8 -*-
"""跟踪池日复盘：昨日预测 vs 今日涨跌的规则判定。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from src.core.backtest_engine import BacktestEngine

VERDICT_BASELINE = "baseline"
VERDICT_CORRECT = "correct"
VERDICT_PARTIAL = "partial"
VERDICT_WRONG = "wrong"
VERDICT_FALSE_NEGATIVE = "false_negative"
VERDICT_FALSE_POSITIVE = "false_positive"
VERDICT_UNKNOWN = "unknown"

_VERDICT_LABELS = {
    VERDICT_BASELINE: "首日不评判",
    VERDICT_CORRECT: "正确",
    VERDICT_PARTIAL: "部分正确",
    VERDICT_WRONG: "错误",
    VERDICT_FALSE_NEGATIVE: "错误（踏空/观望但大涨）",
    VERDICT_FALSE_POSITIVE: "错误（看多但大跌）",
    VERDICT_UNKNOWN: "数据不足",
}

_DIRECTION_LABELS = {
    "up": "看多",
    "down": "看空",
    "flat": "观望/震荡",
}

_OUTCOME_LABELS = {
    "up": "上涨",
    "down": "下跌",
    "neutral": "震荡（中性带内）",
}


def get_global_judgment_rules(band_pct: float = 1.5) -> List[str]:
    """供 Web 展示的统一判定规则说明。"""
    band = abs(float(band_pct))
    return [
        "对比来源：上一有效交易日前最近一条全量分析中的 next_day_action / 操作建议 / 趋势预测",
        f"程序从上述文本推断预期方向（看多 / 看空 / 观望），再与今日涨跌幅对比",
        f"中性波动带：|今日涨跌| ≤ {band}% 时，观望类预测记为震荡；超出带则按方向判对错",
        "看多：今日涨跌 > +带 → 正确；< -带 → 错误（ false_positive ）",
        "看空：今日涨跌 < -带 → 正确；> +带 → 错误",
        "观望但大涨（> +带）→ false_negative（踏空）；无预测文本 → baseline（首日不评判）",
        "有预测但拉不到今日涨跌 → unknown；LLM 复盘段落不得改判 system_verdict",
    ]


def verdict_label(verdict: str) -> str:
    return _VERDICT_LABELS.get(verdict, verdict)


def evaluate_daily_prediction(
    *,
    next_day_action: Optional[str],
    operation_advice: Optional[str] = None,
    trend_prediction: Optional[str] = None,
    today_pct: Optional[float] = None,
    band_pct: float = 1.5,
) -> Dict[str, Any]:
    """
    对比昨日操作建议与今日涨跌幅，返回机器判定（LLM 不得改判）。

    Returns:
        direction_expected, outcome, direction_correct, verdict, verdict_label, ...
    """
    combined_parts = [
        str(next_day_action or "").strip(),
        str(operation_advice or "").strip(),
        str(trend_prediction or "").strip(),
    ]
    combined = " ".join(p for p in combined_parts if p).strip()

    if not combined:
        return {
            "direction_expected": None,
            "outcome": None,
            "direction_correct": None,
            "verdict": VERDICT_BASELINE,
            "verdict_label": verdict_label(VERDICT_BASELINE),
            "today_pct": today_pct,
            "band_pct": band_pct,
        }

    if today_pct is None:
        return {
            "direction_expected": BacktestEngine.infer_direction_expected(combined),
            "outcome": None,
            "direction_correct": None,
            "verdict": VERDICT_UNKNOWN,
            "verdict_label": verdict_label(VERDICT_UNKNOWN),
            "today_pct": None,
            "band_pct": band_pct,
        }

    direction_expected = BacktestEngine.infer_direction_expected(combined)
    outcome, direction_correct = BacktestEngine._classify_outcome(
        stock_return_pct=float(today_pct),
        direction_expected=direction_expected,
        neutral_band_pct=float(band_pct),
    )
    verdict = _map_verdict(
        direction_expected=direction_expected,
        direction_correct=direction_correct,
        outcome=outcome,
        today_pct=float(today_pct),
        band_pct=float(band_pct),
    )

    return {
        "direction_expected": direction_expected,
        "outcome": outcome,
        "direction_correct": direction_correct,
        "verdict": verdict,
        "verdict_label": verdict_label(verdict),
        "today_pct": round(float(today_pct), 2),
        "band_pct": band_pct,
        "prediction_text": combined[:2000],
    }


def _map_verdict(
    *,
    direction_expected: str,
    direction_correct: Optional[bool],
    outcome: Optional[str],
    today_pct: float,
    band_pct: float,
) -> str:
    band = abs(band_pct)

    if direction_correct is True:
        return VERDICT_CORRECT
    if direction_correct is False:
        if direction_expected in ("flat",) and today_pct >= band:
            return VERDICT_FALSE_NEGATIVE
        if direction_expected == "up" and today_pct <= -band:
            return VERDICT_FALSE_POSITIVE
        if direction_expected == "down" and today_pct >= band:
            return VERDICT_WRONG
        return VERDICT_WRONG
    if outcome == "neutral":
        return VERDICT_PARTIAL
    if direction_expected == "flat" and abs(today_pct) > band:
        return VERDICT_FALSE_NEGATIVE if today_pct > 0 else VERDICT_WRONG
    return VERDICT_PARTIAL


def collect_missing_data(
    *,
    next_day_action: Optional[str],
    operation_advice: Optional[str],
    trend_prediction: Optional[str],
    today_pct: Optional[float],
    trend: Optional[Dict[str, Any]],
    sentiment: Optional[Any] = None,
    verdict: Optional[str] = None,
) -> List[Dict[str, str]]:
    """列出影响复盘可信度的缺失项（供 UI 展示）。"""
    missing: List[Dict[str, str]] = []
    combined = " ".join(
        p
        for p in (
            str(next_day_action or "").strip(),
            str(operation_advice or "").strip(),
            str(trend_prediction or "").strip(),
        )
        if p
    ).strip()

    if not combined:
        missing.append(
            {
                "key": "prediction",
                "label": "昨日预测",
                "detail": "无全量分析记录，或未解析出 next_day_action / 操作建议",
            }
        )
    if today_pct is None:
        missing.append(
            {
                "key": "today_pct",
                "label": "今日涨跌幅",
                "detail": "K 线不足 2 根或行情拉取失败，无法对比预测",
            }
        )
    if not trend:
        missing.append(
            {
                "key": "trend",
                "label": "技术面摘要",
                "detail": "趋势/乖离/量比计算不可用",
            }
        )
    if sentiment is None and combined:
        missing.append(
            {
                "key": "sentiment",
                "label": "昨日情绪分",
                "detail": "可选字段缺失，不影响对错判定",
            }
        )
    if verdict == VERDICT_UNKNOWN and combined:
        missing.append(
            {
                "key": "verdict",
                "label": "对错判定",
                "detail": "有预测文本但缺少今日涨跌，结果为「数据不足」",
            }
        )
    return missing


def build_judgment_basis(
    eval_result: Dict[str, Any],
    *,
    bar_date: Optional[str] = None,
) -> List[str]:
    """生成单只股票的可读判断依据（逐步推理链）。"""
    lines: List[str] = []
    band = float(eval_result.get("band_pct") or 1.5)
    if bar_date:
        lines.append(f"技术面基准日：{bar_date}")

    pred = str(eval_result.get("prediction_text") or "").strip()
    if pred:
        snippet = pred if len(pred) <= 160 else pred[:160] + "…"
        lines.append(f"引用预测文本：{snippet}")
    else:
        lines.append("引用预测文本：（无）→ 不评判对错")

    direction = eval_result.get("direction_expected")
    if direction:
        lines.append(
            f"推断预期方向：{_DIRECTION_LABELS.get(str(direction), direction)}"
        )

    today_pct = eval_result.get("today_pct")
    if today_pct is not None:
        lines.append(f"今日实际涨跌：{float(today_pct):+.2f}%")
        lines.append(f"中性波动带：±{band}%（|涨跌|≤{band}% 视为震荡）")

    outcome = eval_result.get("outcome")
    if outcome:
        lines.append(
            f"涨跌归类：{_OUTCOME_LABELS.get(str(outcome), outcome)}"
        )

    dc = eval_result.get("direction_correct")
    if dc is True:
        lines.append("方向一致性：预测方向与今日涨跌一致 → 判「正确」")
    elif dc is False:
        lines.append("方向一致性：预测方向与今日涨跌不一致 → 判「错误」或踏空/看错")
    elif pred and today_pct is None:
        lines.append("方向一致性：无法计算（缺今日涨跌）")

    lines.append(
        f"最终机器结论：{eval_result.get('verdict_label') or verdict_label(str(eval_result.get('verdict') or ''))}"
        f"（{eval_result.get('verdict')}）"
    )
    return lines
