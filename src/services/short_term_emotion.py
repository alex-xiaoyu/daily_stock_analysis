# -*- coding: utf-8 -*-
"""短线复盘 Layer1：市场情绪与周期定位。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional


@dataclass(frozen=True)
class EmotionCycleResult:
    """情绪周期判定结果。"""

    phase: str
    phase_label: str
    tomorrow_hint: str
    position_advice: str
    stats: Dict[str, Any]
    limit_pool_summary: Dict[str, Any]
    participation_mode: str = "full"
    trading_framework: Optional[Dict[str, Any]] = None

    def to_dict(self) -> Dict[str, Any]:
        out = {
            "phase": self.phase,
            "phase_label": self.phase_label,
            "tomorrow_hint": self.tomorrow_hint,
            "position_advice": self.position_advice,
            "participation_mode": self.participation_mode,
            "stats": self.stats,
            "limit_pool_summary": self.limit_pool_summary,
        }
        if self.trading_framework:
            out["trading_framework"] = self.trading_framework
        return out


def _safe_int(val: Any, default: int = 0) -> int:
    try:
        if val is None:
            return default
        return int(val)
    except (TypeError, ValueError):
        return default


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        if val is None:
            return default
        return float(val)
    except (TypeError, ValueError):
        return default


def summarize_limit_up_pool(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """涨停池统计：连板高度、炸板、行业分布。"""
    if not rows:
        return {
            "count": 0,
            "max_boards": 0,
            "avg_boards": 0.0,
            "broken_count": 0,
            "broken_rate": None,
            "top_industries": [],
            "leaders": [],
        }

    boards = [_safe_int(r.get("consecutive_boards")) for r in rows]
    broken = sum(1 for r in rows if _safe_int(r.get("break_count")) > 0)
    industries: Dict[str, int] = {}
    for r in rows:
        ind = str(r.get("industry") or "").strip() or "未知"
        industries[ind] = industries.get(ind, 0) + 1
    top_ind = sorted(industries.items(), key=lambda x: x[1], reverse=True)[:5]

    leaders = []
    for r in rows[:8]:
        leaders.append(
            {
                "code": r.get("code"),
                "name": r.get("name"),
                "boards": _safe_int(r.get("consecutive_boards")),
                "industry": r.get("industry"),
                "break_count": _safe_int(r.get("break_count")),
            }
        )

    cnt = len(rows)
    return {
        "count": cnt,
        "max_boards": max(boards) if boards else 0,
        "avg_boards": round(sum(boards) / cnt, 2) if cnt else 0.0,
        "broken_count": broken,
        "broken_rate": round(broken / cnt, 3) if cnt else None,
        "top_industries": [{"name": n, "count": c} for n, c in top_ind],
        "leaders": leaders,
    }


def classify_emotion_cycle(
    stats: Optional[Dict[str, Any]],
    *,
    limit_summary: Optional[Dict[str, Any]] = None,
) -> EmotionCycleResult:
    """
    根据涨跌家数、涨跌停与涨停池梯队粗判情绪阶段。

    phase: ice_chaos | startup | climax | divergence | neutral

    阈值对齐「A股短线选票核心策略系统」v2：
    - 冰点/回暖：涨停<50 → 低吸为主
    - 发酵/主升：涨停 80~150 且连板 3~5 → 接力为主
    - 高潮：涨停>100 且最高板≥4 且炸板率>50%（或极高连板）→ 极轻仓
    - 退潮：高炸板+断层、或跌停偏多
    """
    stats = stats or {}
    limit_summary = limit_summary or {}

    up = _safe_int(stats.get("up_count"))
    down = _safe_int(stats.get("down_count"))
    flat = _safe_int(stats.get("flat_count"))
    limit_up = _safe_int(stats.get("limit_up_count"))
    limit_down = _safe_int(stats.get("limit_down_count"))
    total = max(1, up + down + flat)
    up_ratio = up / total
    max_boards = _safe_int(limit_summary.get("max_boards"))
    broken_rate = limit_summary.get("broken_rate")
    br = float(broken_rate) if broken_rate is not None else None

    # --- 冰点/回暖（涨停稀少优先于泛化退潮）---
    if limit_up < 50:
        phase, label = "ice_chaos", "冰点/回暖"
        hint = "冰点/回暖：涨停偏少，明日低吸为主，轻仓试错首板/弱转强。"
        advice = "总仓≤10%，单票≤5%；禁追高，只做主线弱转强。"
    # --- 退潮 ---
    elif limit_down >= 20 and up_ratio < 0.4:
        phase, label = "divergence", "退潮"
        hint = "退潮：高标杀跌、涨停溢价下降，明日空仓或极轻仓观望。"
        advice = "总仓≤5%；禁接力追高，持仓 -1.5% 止损。"
    elif br is not None and br >= 0.5 and limit_up < 80 and max_boards < 4:
        phase, label = "divergence", "退潮"
        hint = "炸板率高且连板断层，情绪退潮，明日观望或极轻仓低吸前排。"
        advice = "总仓≤5%，最多 5 只观察；单票≤3%。"
    # --- 高潮 ---
    elif limit_up > 100 and max_boards >= 4 and (br is None or br > 0.5):
        phase, label = "climax", "高潮"
        hint = "高潮：涨停过百、高标林立、炸板率高；明日极轻仓，前排低位接力或炸板后低吸。"
        advice = "总仓≤20%，单票≤10%；最多 7 只最强票，禁中后排追高。"
    elif limit_up >= 55 or max_boards >= 5:
        phase, label = "climax", "高潮"
        hint = "情绪高位，明日易分歧；降仓，前排龙头/低位接力，以低吸接力为主。"
        advice = "总仓≤20%，单票≤10%；-1.5% 止损，+8%~+10% 止盈。"
    # --- 发酵/主升 ---
    elif 80 <= limit_up <= 150 and max_boards >= 3 and (br is None or br <= 0.5):
        phase, label = "startup", "发酵/主升"
        hint = "发酵/主升：接力/追涨停窗口，攻击前排龙头，须主线+资金过滤。"
        advice = "总仓≤30%，单票≤15%；封单强才上，弱转强立即降仓。"
    elif 50 <= limit_up < 80 and max_boards >= 2:
        phase, label = "startup", "回暖/发酵"
        hint = "情绪修复中，首板/二板性价比尚可，可轻仓接力+低吸混合。"
        advice = "总仓≤25%，单票≤12%；精选主线前排。"
    else:
        phase, label = "neutral", "震荡/中性"
        hint = "情绪中性，精选共振票，不做普涨假设。"
        advice = "总仓≤20%，单票≤10%；只做过滤后前排。"

    if br is not None and br >= 0.35 and phase == "startup" and limit_up < 80:
        phase, label = "divergence", "退潮"
        hint = "炸板率偏高且涨停不多，发酵转分歧，明日降低追高。"
        advice = "总仓≤10%，观望或只做回封/低吸前排。"

    if br is not None and br > 0.5 and phase not in ("ice_chaos", "divergence", "climax"):
        advice = f"{advice.split('；')[0]}；炸板率>50% 再降仓，禁中后排接力。"

    from src.services.short_term_trading_framework import (
        build_trading_framework,
        participation_mode_for_phase,
    )

    stats_out = {
        "up_count": up,
        "down_count": down,
        "flat_count": flat,
        "up_ratio": round(up_ratio, 3),
        "limit_up_count": limit_up,
        "limit_down_count": limit_down,
        "total_amount_yi": round(_safe_float(stats.get("total_amount")), 2),
    }
    framework = build_trading_framework(
        phase=phase,
        phase_label=label,
        limit_summary=limit_summary,
        stats=stats_out,
        broken_rate=broken_rate,
    )
    return EmotionCycleResult(
        phase=phase,
        phase_label=label,
        tomorrow_hint=hint,
        position_advice=advice,
        stats=stats_out,
        limit_pool_summary=limit_summary,
        participation_mode=participation_mode_for_phase(phase),
        trading_framework=framework,
    )


def _stats_from_limit_pool(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """历史复盘：无全市场截面时用涨停池条数近似情绪强度。"""
    cnt = len(rows)
    return {
        "up_count": 0,
        "down_count": 0,
        "flat_count": 0,
        "limit_up_count": cnt,
        "limit_down_count": 0,
        "note": "historical_limit_pool_only",
    }


def build_emotion_from_snapshot(
    *,
    market_stats: Optional[Dict[str, Any]] = None,
    limit_rows: Optional[List[Dict[str, Any]]] = None,
) -> EmotionCycleResult:
    """由已缓存的大盘快照构建情绪结果（不再打 API）。"""
    rows = limit_rows or []
    limit_summary = summarize_limit_up_pool(rows)
    stats = market_stats
    if not stats and rows:
        stats = _stats_from_limit_pool(rows)
    return classify_emotion_cycle(stats, limit_summary=limit_summary)


def build_emotion_snapshot(
    fetcher: Any,
    *,
    limit_pool_n: int = 30,
    bar_date: Optional[str] = None,
    use_live_market_stats: bool = True,
) -> EmotionCycleResult:
    """拉取市场统计 + 涨停池并判定情绪周期。"""
    date_arg = bar_date.replace("-", "") if bar_date else None

    rows: List[Dict[str, Any]] = []
    try:
        rows = fetcher.get_limit_up_pool(date=date_arg, n=limit_pool_n) or []
    except Exception:
        rows = []

    limit_summary = summarize_limit_up_pool(rows)

    stats = None
    if use_live_market_stats:
        try:
            stats = fetcher.get_market_stats()
        except Exception:
            stats = None
    if not stats and rows:
        stats = _stats_from_limit_pool(rows)

    return classify_emotion_cycle(stats, limit_summary=limit_summary)
