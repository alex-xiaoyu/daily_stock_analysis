# -*- coding: utf-8 -*-
"""每日选股：规则候选 + LLM 交叉复核（对照环境、标注数据缺口，不编造）。"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence

from src.config import Config, get_config
from src.services.stock_memory_evaluation import is_spot_degraded_for_daily_picks_llm

logger = logging.getLogger(__name__)


@dataclass
class DailyPicksLlmResult:
    """LLM 交叉复核输出。"""

    markdown: str = ""
    used_llm: bool = False
    fallback_reason: str = ""


def _pick_brief(pick: Any, *, track: str) -> Dict[str, Any]:
    return {
        "code": pick.code,
        "name": pick.name,
        "track": track,
        "signal_score": pick.signal_score,
        "composite_score": pick.composite_score,
        "buy_signal": pick.buy_signal,
        "trend_status": pick.trend_status,
        "bias_ma5_pct": round(float(pick.bias_ma5), 2),
        "volume_ratio_5d": round(float(pick.volume_ratio_5d), 2),
        "today_change_pct": round(float(pick.today_change_pct), 2),
        "turnover_rate_pct": round(float(pick.turnover_rate), 2),
        "amount_yi": round(float(pick.amount_yi), 2),
        "inflow_5d_yi": round(float(pick.inflow_5d) / 1e8, 2),
        "signal_reasons": list(pick.signal_reasons[:4]),
        "risk_factors": list(pick.risk_factors[:4]),
        "entry_hint": pick.entry_hint or "",
        "stop_hint": pick.stop_hint or "",
        "tomorrow_action": getattr(pick, "tomorrow_action", "") or "",
        "ref_close": round(float(getattr(pick, "ref_close", 0) or 0), 2),
        "is_new_pick": bool(pick.is_new_pick),
    }


def collect_data_gaps(filter_ctx: Any) -> List[Dict[str, str]]:
    """汇总本轮选股已知的数据缺口，供模型显式处理。"""
    gaps: List[Dict[str, str]] = []
    spot = getattr(filter_ctx, "spot_source", "") or ""
    if spot:
        gaps.append({"key": "spot", "label": "全市场现货", "detail": spot})
    if not getattr(filter_ctx, "spot_has_turnover", True):
        gaps.append(
            {
                "key": "turnover",
                "label": "换手率",
                "detail": "现货表无换手率列，规则层已跳过换手率硬过滤",
            }
        )
    note = (getattr(filter_ctx, "market_note", None) or "").strip()
    if note and ("失败" in note or "不足" in note or "unknown" in note.lower()):
        gaps.append({"key": "index", "label": "大盘指数", "detail": note})
    rt = getattr(filter_ctx, "runtime", None)
    if rt:
        if getattr(rt, "require_sector", False) and not getattr(
            filter_ctx, "strong_sector_names", set()
        ):
            gaps.append(
                {
                    "key": "sector",
                    "label": "板块涨跌榜",
                    "detail": "已开启板块过滤但板块强势集合为空或未加载",
                }
            )
        if getattr(rt, "require_fund_flow", False):
            gaps.append(
                {
                    "key": "fund_flow_policy",
                    "label": "个股资金流",
                    "detail": "已开启资金过滤；单票缺失时规则默认不放行（fail_open=false）",
                }
            )
    if getattr(filter_ctx, "fail_open", False):
        gaps.append(
            {
                "key": "fail_open",
                "label": "缺数据放行",
                "detail": "DAILY_PICKS_FAIL_OPEN=true，缺板块/资金时规则可能放行",
            }
        )
    return gaps


def build_cross_check_payload(
    *,
    winrate_picks: Sequence[Any],
    momentum_picks: Sequence[Any],
    filter_ctx: Any,
    global_note: str = "",
    dual_stats: str = "",
    date_str: str = "",
) -> Dict[str, Any]:
    rt = getattr(filter_ctx, "runtime", None)
    return {
        "target_trade_date": date_str,
        "environment": {
            "regime": getattr(filter_ctx, "regime", None).value
            if getattr(filter_ctx, "regime", None)
            else "unknown",
            "market_note": getattr(filter_ctx, "market_note", "") or "",
            "summary_line": filter_ctx.summary_line() if hasattr(filter_ctx, "summary_line") else "",
            "mode": getattr(rt, "mode", "") if rt else "",
            "filters_enabled": list(getattr(filter_ctx, "filters_enabled", []) or []),
        },
        "global_note": (global_note or "").strip(),
        "scan_stats": (dual_stats or "").strip(),
        "data_gaps": collect_data_gaps(filter_ctx),
        "rule_engine_note": (
            "下列标的已通过量化规则（均线/乖离/信号/流动性等）初筛；"
            "请你独立复核，可与规则结论一致或提出保留/降级/观望。"
        ),
        "winrate_candidates": [_pick_brief(p, track="winrate") for p in winrate_picks],
        "momentum_candidates": [_pick_brief(p, track="momentum") for p in momentum_picks],
    }


def _cross_check_prompt(payload: Dict[str, Any]) -> str:
    return (
        "你是 A 股短线策略顾问。下方 JSON 为「量化规则引擎」初筛结果与环境快照。\n"
        "你的任务是做**交叉复核**，不是重复计算指标。\n\n"
        "硬性要求：\n"
        "1. 对 data_gaps 中每一项，在报告中单独说明「缺失/降级」及对结论的影响；"
        "不得编造未提供的数字。\n"
        "2. **每只候选必须写清翌日开盘纪律**（相对 ref_close 昨收的跳空%）："
        "① 低开多少%**不买**；② 低开/平开多少%**可买**（回踩 MA5/昨收条件）；"
        "③ **超预期**高开多少%仍可小仓试；④ 高开多少%**禁止追涨**。"
        "禁止只写「观察」「观望」而不给数字阈值。\n"
        "3. 逐表点评最大风险；数据不足写「数据不足，无法判断 XXX」，不得编造。\n"
        "4. 每表 Top3（代码+一句话操作要点）。总结明日整体仓位倾向。\n"
        "5. 使用 Markdown，小节标题用 ###；不要输出 JSON。\n\n"
        f"```json\n{json.dumps(payload, ensure_ascii=False, indent=2)}\n```"
    )


def _fallback_markdown(reason: str) -> str:
    return (
        "### 模型交叉复核\n\n"
        f"> 未调用大模型：{reason}\n\n"
        "- 当前展示列表**仅来自量化规则**，未经模型对照。\n"
        "- 配置 `LITELLM_MODEL` 与 API Key 后，设置 `DAILY_PICKS_LLM_ENABLED=true` 可启用交叉复核。\n"
    )


def is_daily_picks_llm_enabled(config: Optional[Config] = None) -> bool:
    cfg = config or get_config()
    if getattr(cfg, "daily_picks_llm_enabled", True):
        return True
    return bool(getattr(cfg, "daily_picks_llm_review", False))


def run_daily_picks_llm_cross_check(
    *,
    winrate_picks: Sequence[Any],
    momentum_picks: Sequence[Any],
    filter_ctx: Any,
    global_note: str = "",
    dual_stats: str = "",
    date_str: str = "",
    analyzer: Any = None,
    config: Optional[Config] = None,
) -> DailyPicksLlmResult:
    """规则候选 → LLM 交叉复核 Markdown。"""
    cfg = config or get_config()
    if not is_daily_picks_llm_enabled(cfg):
        return DailyPicksLlmResult(
            markdown="",
            used_llm=False,
            fallback_reason="DAILY_PICKS_LLM_ENABLED=false",
        )

    if not winrate_picks and not momentum_picks:
        return DailyPicksLlmResult(
            markdown=(
                "### 模型交叉复核\n\n"
                "> 规则层双表均为空，未调用模型。请检查行情完整性或放宽 balanced 阈值。\n"
            ),
            used_llm=False,
            fallback_reason="empty_candidates",
        )

    require_complete = getattr(cfg, "daily_picks_llm_require_complete_data", True)
    if require_complete and filter_ctx is not None:
        spot_src = getattr(filter_ctx, "spot_source", "") or ""
        has_turn = bool(getattr(filter_ctx, "spot_has_turnover", True))
        if is_spot_degraded_for_daily_picks_llm(spot_src, has_turnover=has_turn):
            gaps = collect_data_gaps(filter_ctx)
            gap_txt = "；".join(
                f"{g.get('label')}: {g.get('detail')}"
                for g in gaps[:4]
                if isinstance(g, dict)
            )
            return DailyPicksLlmResult(
                markdown=_fallback_markdown(
                    f"全市场现货降级（{spot_src or '未知'}），未调用模型交叉复核。"
                    + (f" 缺口: {gap_txt}" if gap_txt else "")
                ),
                used_llm=False,
                fallback_reason="degraded_spot",
            )

    payload = build_cross_check_payload(
        winrate_picks=winrate_picks,
        momentum_picks=momentum_picks,
        filter_ctx=filter_ctx,
        global_note=global_note,
        dual_stats=dual_stats,
        date_str=date_str,
    )

    if analyzer is None:
        try:
            from src.analyzer import GeminiAnalyzer

            analyzer = GeminiAnalyzer(config=cfg)
        except Exception as exc:
            logger.warning("[每日选股] LLM 初始化失败: %s", exc)
            return DailyPicksLlmResult(
                markdown=_fallback_markdown(f"LLM 不可用（{exc}）"),
                used_llm=False,
                fallback_reason=str(exc),
            )

    if not getattr(analyzer, "is_available", lambda: True)():
        return DailyPicksLlmResult(
            markdown=_fallback_markdown("未配置 LITELLM_MODEL / API Key"),
            used_llm=False,
            fallback_reason="llm_not_configured",
        )

    max_w = max(3, int(getattr(cfg, "daily_picks_llm_max_winrate", 10)))
    max_m = max(2, int(getattr(cfg, "daily_picks_llm_max_momentum", 8)))
    payload["winrate_candidates"] = payload["winrate_candidates"][:max_w]
    payload["momentum_candidates"] = payload["momentum_candidates"][:max_m]

    prompt = _cross_check_prompt(payload)
    max_tokens = int(getattr(cfg, "daily_picks_llm_max_tokens", 2400))
    temperature = float(getattr(cfg, "daily_picks_llm_temperature", 0.35))

    try:
        text = analyzer.generate_text(
            prompt,
            max_tokens=max_tokens,
            temperature=temperature,
        )
        if text and text.strip():
            body = text.strip()
            if not body.startswith("###"):
                body = f"### 模型交叉复核\n\n{body}"
            return DailyPicksLlmResult(markdown=f"\n\n{body}\n", used_llm=True)
    except Exception as exc:
        logger.warning("[每日选股] LLM 交叉复核失败: %s", exc)

    return DailyPicksLlmResult(
        markdown=_fallback_markdown("模型调用失败，已保留规则结果"),
        used_llm=False,
        fallback_reason="llm_call_failed",
    )
