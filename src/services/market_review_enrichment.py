# -*- coding: utf-8 -*-
"""大盘复盘：从短线大盘缓存等来源补充情绪/涨停池/板块等上下文。"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.core.trading_calendar import get_effective_trading_date
from src.services.short_term_emotion import build_emotion_from_snapshot, summarize_limit_up_pool

logger = logging.getLogger(__name__)

_REPO = Path(__file__).resolve().parents[2]
_MARKET_CACHE_DIR = _REPO / "data" / "short_term_market"


def _load_market_cache(bar_date: Optional[str] = None) -> Optional[Dict[str, Any]]:
    date_str = bar_date or get_effective_trading_date("cn").strftime("%Y-%m-%d")
    path = _MARKET_CACHE_DIR / f"{date_str}.json"
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.debug("[MarketReview] 读取大盘缓存失败 %s: %s", path, exc)
        return None


def build_cn_market_review_enrichment(
    *,
    bar_date: Optional[str] = None,
    overview_stats: Optional[Dict[str, Any]] = None,
) -> str:
    """构建注入大盘 Prompt 的增强数据块（Markdown）。"""
    cache = _load_market_cache(bar_date)
    if not cache and not overview_stats:
        return "## 增强数据\n（无短线大盘缓存；情绪/炸板/连板数据可能缺失，请在报告中标注。）\n"

    stats = dict(overview_stats or {})
    if cache:
        stats.update(cache.get("market_stats") or {})

    limit_rows: List[Dict[str, Any]] = list(cache.get("limit_up_pool") or []) if cache else []
    limit_summary = summarize_limit_up_pool(limit_rows)
    emotion = build_emotion_from_snapshot(
        market_stats=stats if stats else None,
        limit_rows=limit_rows,
    )

    lines = ["## 增强数据（短线大盘缓存 + 情绪模型）", ""]

    lines.append("### 情绪周期（程序判定，报告第二章须引用或修正）")
    lines.append(
        f"- 阶段：`{emotion.phase}` / {emotion.phase_label}；参与模式：`{emotion.participation_mode}`"
    )
    lines.append(f"- 明日提示：{emotion.tomorrow_hint}")
    lines.append(f"- 仓位建议：{emotion.position_advice}")
    lines.append("")

    lines.append("### 涨停池结构（程序统计）")
    br = limit_summary.get("broken_rate")
    br_s = f"{float(br) * 100:.1f}%" if br is not None else "—"
    lines.extend(
        [
            f"- 涨停池样本数：{limit_summary.get('count', 0)}",
            f"- 最高连板：{limit_summary.get('max_boards', 0)} 板；平均连板：{limit_summary.get('avg_boards', 0)}",
            f"- 炸板家数：{limit_summary.get('broken_count', 0)}；炸板率：{br_s}",
        ]
    )
    top_ind = limit_summary.get("top_industries") or []
    if top_ind:
        ind_s = "、".join(f"{x.get('name')}({x.get('count')})" for x in top_ind[:5])
        lines.append(f"- 涨停行业集中：{ind_s}")
    leaders = limit_summary.get("leaders") or []
    if leaders:
        lines.append("- 连板前排：")
        for ld in leaders[:5]:
            lines.append(
                f"  - {ld.get('name')}({ld.get('code')}) {ld.get('boards')}板 "
                f"炸板{ld.get('break_count', 0)}次 · {ld.get('industry', '')}"
            )
    lines.append("")

    if cache:
        rankings = cache.get("sector_rankings") or {}
        top = list(rankings.get("top") or [])[:5]
        bottom = list(rankings.get("bottom") or [])[:5]
        if top or bottom:
            lines.append("### 板块涨跌（缓存 Top5，第四章须展开驱动逻辑）")
            if top:
                lines.append("- **涨幅前5**：" + "；".join(
                    f"{s.get('name')}({float(s.get('change_pct', 0)):+.2f}%)"
                    for s in top
                ))
            if bottom:
                lines.append("- **跌幅前5**：" + "；".join(
                    f"{s.get('name')}({float(s.get('change_pct', 0)):+.2f}%)"
                    for s in bottom
                ))
            lines.append("")

        spot = cache.get("spot_market") or {}
        if spot.get("rows"):
            lines.append(
                f"### 全市场现货\n- 已缓存 {spot.get('rows')} 只股票截面（{spot.get('source', '')}），"
                "可用于验证普跌/普涨与板块分化。"
            )
            lines.append("")

    lines.append("### 资金与技术（数据可用性）")
    lines.append("- 北向资金：实时接口未稳定接入 → 报告中写「数据缺失」或结合新闻推断。")
    lines.append("- 主力资金：请结合涨停池成交额、板块集中度与新闻；无汇总数字勿编造。")
    lines.append("- 指数均线 MA5/10/20/60：若上方指数表无量能/均线字段，请据点位与涨跌幅描述趋势，勿写具体均线数值。")
    lines.append("")

    total_amt = stats.get("total_amount")
    if total_amt:
        lines.append("### 量价提示")
        lines.append(
            f"- 当日两市成交额约 **{float(total_amt):.0f} 亿元**（第三章须解读放量/缩量含义）；"
            "昨日/5日均量若未给出，请标注「待历史序列补全」勿编造百分比。"
        )
        lines.append("")

    fetched = cache.get("fetched_at") if cache else None
    if fetched:
        lines.append(f"*增强数据截至：{fetched}*")

    return "\n".join(lines)
