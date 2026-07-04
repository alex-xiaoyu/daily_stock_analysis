# -*- coding: utf-8 -*-
"""短线复盘：高炸板/低连板环境下的分数风险调整。"""

from __future__ import annotations

import logging
from typing import Any, List

from src.services.short_term_scoring import ShortTermScore, _tier

logger = logging.getLogger(__name__)


def apply_risk_score_adjustment(
    scores: List[ShortTermScore],
    emotion: Any,
    *,
    enabled: bool = True,
    max_bomb_deduction: float = 5.0,
) -> tuple[List[ShortTermScore], float]:
    """
    炸板率>50% 时总分下调（默认最多 8 分）；仅低连板高度时下调 3 分。

    Returns:
        (adjusted_scores, penalty_applied)
    """
    if not enabled or not scores:
        return scores, 0.0

    for s in scores:
        for sig in s.signals:
            if str(sig).startswith("风险扣分-"):
                try:
                    return scores, float(str(sig).split("-", 1)[1])
                except (TypeError, ValueError):
                    return scores, 0.0

    summary = getattr(emotion, "limit_pool_summary", None) or {}
    if isinstance(summary, dict):
        broken_rate = summary.get("broken_rate")
        max_boards = int(summary.get("max_boards") or 0)
    else:
        broken_rate = None
        max_boards = 0

    bomb_cap = max(0.0, float(max_bomb_deduction))
    penalty = 0.0
    if broken_rate is not None and float(broken_rate) > 0.5:
        penalty = bomb_cap
    elif max_boards < 3:
        penalty = 3.0

    if penalty <= 0:
        return scores, 0.0

    for s in scores:
        s.total = max(0.0, s.total - penalty)
        s.tier = _tier(s.total)
        if "risk_penalty" not in s.signals:
            s.signals = list(s.signals) + [f"风险扣分-{penalty:.0f}"]

    logger.info(
        "[ShortTerm] 风险调整扣分 %.0f（炸板率=%s 最高板=%s）",
        penalty,
        broken_rate,
        max_boards,
    )
    return scores, penalty
