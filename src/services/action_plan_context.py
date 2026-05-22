# -*- coding: utf-8 -*-
"""大盘/板块/资金流/持仓风险 → 次日可执行计划上下文（喂给 LLM）。"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

DEEP_LOSS_PCT = -8.0
TAKE_PROFIT_PCT = 6.0

_PASSIVE_PHRASES = (
    "持有观察",
    "保持观望",
    "持仓观察",
    "观望",
    "观察",
)


def _safe_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        numeric = float(value)
        if numeric != numeric:
            return None
        return numeric
    except (TypeError, ValueError):
        return None


def _normalize_board_name(value: Any) -> str:
    return (str(value or "")).strip().replace(" ", "")


def classify_market_regime(overview: Any) -> str:
    """根据涨跌家数与中位数粗分大盘：偏强 / 偏弱 / 震荡。"""
    down = getattr(overview, "down_count", 0) or 0
    up = getattr(overview, "up_count", 0) or 0
    median = getattr(overview, "median_change_pct", None)
    main_median = getattr(overview, "main_board_median_change_pct", None)
    ref = main_median if main_median is not None else median

    if ref is not None:
        if ref <= -1.0 or (down > 0 and up > 0 and down >= up * 1.8):
            return "偏弱"
        if ref >= 1.0 and up > down * 1.3:
            return "偏强"

    if down > 0 and up > 0:
        ratio = down / max(up, 1)
        if ratio >= 2.0:
            return "偏弱"
        if ratio <= 0.55 and up > down:
            return "偏强"
    return "震荡"


def summarize_market_overview(overview: Any) -> Dict[str, Any]:
    """将 MarketOverview 转为 Prompt 用结构化摘要。"""
    if overview is None:
        return {"available": False}

    indices: List[Dict[str, Any]] = []
    for idx in getattr(overview, "indices", []) or []:
        indices.append(
            {
                "name": getattr(idx, "name", ""),
                "code": getattr(idx, "code", ""),
                "change_pct": getattr(idx, "change_pct", None),
                "amount_yi": round(getattr(idx, "amount", 0) / 1e8, 2)
                if getattr(idx, "amount", None)
                else None,
                "amplitude": getattr(idx, "amplitude", None),
            }
        )

    regime = classify_market_regime(overview)
    return {
        "available": True,
        "date": getattr(overview, "date", ""),
        "regime": regime,
        "up_count": getattr(overview, "up_count", None),
        "down_count": getattr(overview, "down_count", None),
        "limit_up_count": getattr(overview, "limit_up_count", None),
        "limit_down_count": getattr(overview, "limit_down_count", None),
        "total_amount_yi": getattr(overview, "total_amount", None),
        "median_change_pct": getattr(overview, "median_change_pct", None),
        "main_board_median_change_pct": getattr(overview, "main_board_median_change_pct", None),
        "indices": indices,
        "top_sectors": getattr(overview, "top_sectors", []) or [],
        "bottom_sectors": getattr(overview, "bottom_sectors", []) or [],
        "note": (
            f"大盘环境判定为「{regime}」。制定个股次日计划时必须与此一致："
            "偏弱市优先减仓/止损与降低仓位，偏强市方可考虑回踩加仓。"
        ),
    }


def _match_boards_to_rankings(
    belong_boards: List[Dict[str, Any]],
    sector_rankings: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """匹配个股所属板块在资金/涨跌榜中的位置。"""
    top = sector_rankings.get("top") if isinstance(sector_rankings, dict) else []
    bottom = sector_rankings.get("bottom") if isinstance(sector_rankings, dict) else []
    top_names = {
        _normalize_board_name(item.get("name")): item
        for item in (top or [])
        if isinstance(item, dict) and item.get("name")
    }
    bottom_names = {
        _normalize_board_name(item.get("name")): item
        for item in (bottom or [])
        if isinstance(item, dict) and item.get("name")
    }

    matched: List[Dict[str, Any]] = []
    for board in belong_boards:
        if not isinstance(board, dict):
            continue
        name = _normalize_board_name(board.get("name"))
        if not name:
            continue
        entry: Dict[str, Any] = {"name": board.get("name"), "type": board.get("type")}
        if name in top_names:
            entry["strength"] = "资金/涨幅靠前"
            entry["flow_or_change"] = top_names[name].get("net_inflow") or top_names[name].get(
                "change_pct"
            )
        elif name in bottom_names:
            entry["strength"] = "资金/涨幅靠后"
            entry["flow_or_change"] = bottom_names[name].get("net_inflow") or bottom_names[
                name
            ].get("change_pct")
        else:
            entry["strength"] = "未上榜（中性）"
        matched.append(entry)
    return matched


def summarize_capital_flow(
    fundamental_context: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    block = (
        fundamental_context.get("capital_flow", {})
        if isinstance(fundamental_context, dict)
        else {}
    )
    data = block.get("data", {}) if isinstance(block, dict) else {}
    stock_flow = data.get("stock_flow", {}) if isinstance(data, dict) else {}
    sector_rankings = data.get("sector_rankings", {}) if isinstance(data, dict) else {}

    main_1d = _safe_float(stock_flow.get("main_net_inflow"))
    inflow_5d = _safe_float(stock_flow.get("inflow_5d"))
    inflow_10d = _safe_float(stock_flow.get("inflow_10d"))

    trend = "数据缺失"
    if main_1d is not None or inflow_5d is not None:
        if (inflow_5d or 0) < 0 and (main_1d or 0) < 0:
            trend = "持续流出"
        elif (inflow_5d or 0) > 0 and (main_1d or 0) > 0:
            trend = "持续流入"
        elif (main_1d or 0) < 0 <= (inflow_5d or 0):
            trend = "短期流出、中期仍流入"
        elif (main_1d or 0) > 0 >= (inflow_5d or 0):
            trend = "短期流入、中期走弱"
        elif main_1d is not None:
            trend = "当日净流入" if main_1d > 0 else "当日净流出"

    return {
        "status": block.get("status", "unknown"),
        "main_net_inflow": main_1d,
        "inflow_5d": inflow_5d,
        "inflow_10d": inflow_10d,
        "flow_trend_label": trend,
        "sector_rankings": sector_rankings,
    }


def build_holdings_risk(user_holdings: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not isinstance(user_holdings, dict):
        return None

    cost = _safe_float(user_holdings.get("cost_price"))
    current = _safe_float(user_holdings.get("current_price"))
    unrealized = _safe_float(user_holdings.get("unrealized_pnl_pct"))
    if unrealized is None and cost and current and cost > 0:
        unrealized = (current - cost) / cost * 100.0

    cost_stop = round(cost * (1 + DEEP_LOSS_PCT / 100.0), 2) if cost else None
    cost_take = round(cost * (1 + TAKE_PROFIT_PCT / 100.0), 2) if cost else None

    rules: List[str] = []
    if unrealized is not None and unrealized <= DEEP_LOSS_PCT:
        rules.append(f"浮亏≤{DEEP_LOSS_PCT}%：次日计划必须含减仓或止损+具体价格")
    if unrealized is not None and unrealized >= TAKE_PROFIT_PCT:
        rules.append(f"浮盈≥{TAKE_PROFIT_PCT}%：次日计划必须含止盈或移动止损+具体价格")

    return {
        "cost_price": cost,
        "current_price": current,
        "unrealized_pnl_pct": round(unrealized, 2) if unrealized is not None else None,
        "quantity": user_holdings.get("quantity"),
        "market_value": user_holdings.get("market_value"),
        "cost_based_stop_price": cost_stop,
        "cost_based_take_price": cost_take,
        "deep_loss_triggered": unrealized is not None and unrealized <= DEEP_LOSS_PCT,
        "take_profit_triggered": unrealized is not None and unrealized >= TAKE_PROFIT_PCT,
        "mandatory_rules": rules,
    }


def build_trading_action_context(
    *,
    market_environment: Optional[Dict[str, Any]] = None,
    fundamental_context: Optional[Dict[str, Any]] = None,
    user_holdings: Optional[Dict[str, Any]] = None,
    trend_analysis: Optional[Dict[str, Any]] = None,
    intraday_session: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """聚合次日计划所需的宏观/板块/资金/持仓风险上下文。"""
    belong_boards: List[Dict[str, Any]] = []
    if isinstance(fundamental_context, dict):
        raw_boards = fundamental_context.get("belong_boards")
        if isinstance(raw_boards, list):
            belong_boards = [b for b in raw_boards if isinstance(b, dict)]

    capital = summarize_capital_flow(fundamental_context)
    sector_rankings = capital.get("sector_rankings") or {}
    if not sector_rankings and market_environment:
        sector_rankings = {
            "top": market_environment.get("top_sectors") or [],
            "bottom": market_environment.get("bottom_sectors") or [],
        }

    sector_position = {
        "belong_boards": belong_boards,
        "board_signals": _match_boards_to_rankings(belong_boards, sector_rankings),
    }

    ctx: Dict[str, Any] = {
        "market_environment": market_environment or {"available": False},
        "sector_position": sector_position,
        "capital_flow": capital,
        "holdings_risk": build_holdings_risk(user_holdings),
    }
    if trend_analysis:
        ctx["trend_signal"] = {
            "buy_signal": trend_analysis.get("buy_signal"),
            "signal_score": trend_analysis.get("signal_score"),
            "trend_status": trend_analysis.get("trend_status"),
        }
    if intraday_session:
        ctx["intraday_session"] = intraday_session
    return ctx


def is_passive_next_day_action(text: Optional[str]) -> bool:
    if not text or not str(text).strip():
        return True
    normalized = str(text).strip()
    if normalized in _PASSIVE_PHRASES:
        return True
    has_price = any(token in normalized for token in ("元", "止损", "止盈", "减仓", "清仓", "%"))
    has_ratio = any(token in normalized for token in ("%", "成", "仓"))
    if not has_price and not has_ratio:
        if any(p in normalized for p in _PASSIVE_PHRASES):
            return True
    return False


def _pick_stop_take_prices(
    context: Dict[str, Any],
    result_dashboard: Optional[Dict[str, Any]],
) -> Tuple[Optional[float], Optional[float]]:
    stop_p = None
    take_p = None

    risk = (context.get("trading_action_context") or {}).get("holdings_risk") or {}
    if risk.get("cost_based_stop_price"):
        stop_p = _safe_float(risk.get("cost_based_stop_price"))

    battle = (result_dashboard or {}).get("battle_plan") if isinstance(result_dashboard, dict) else {}
    sniper = battle.get("sniper_points") if isinstance(battle, dict) else {}
    if isinstance(sniper, dict):
        for key in ("stop_loss", "take_profit"):
            raw = sniper.get(key)
            if not raw:
                continue
            import re

            match = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*元", str(raw))
            if match:
                val = _safe_float(match.group(1))
                if key == "stop_loss" and val:
                    stop_p = stop_p or val
                if key == "take_profit" and val:
                    take_p = take_p

    trend = context.get("trend_analysis") or {}
    if take_p is None and isinstance(trend, dict):
        levels = trend.get("resistance_levels")
        if isinstance(levels, list) and levels:
            take_p = _safe_float(levels[0])
        if take_p is None:
            take_p = _safe_float(trend.get("ma20"))
    today = context.get("today") or {}
    if take_p is None and isinstance(today, dict):
        take_p = _safe_float(today.get("high"))

    return stop_p, take_p


def strengthen_next_day_action(result: Any, context: Dict[str, Any]) -> Any:
    """
    当 LLM 输出过于被动时，按持仓风险/大盘/资金流生成结构化次日计划兜底。
    """
    if not getattr(result, "success", True):
        return result

    trading_ctx = context.get("trading_action_context")
    if not isinstance(trading_ctx, dict):
        return result
    risk = trading_ctx.get("holdings_risk")
    if not isinstance(risk, dict):
        return result

    dashboard = getattr(result, "dashboard", None) or {}
    core = dashboard.get("core_conclusion") if isinstance(dashboard, dict) else {}
    if not isinstance(core, dict):
        core = {}
        dashboard["core_conclusion"] = core
    pos = core.get("position_advice")
    if not isinstance(pos, dict):
        pos = {}
        core["position_advice"] = pos

    current = pos.get("next_day_action")
    if not is_passive_next_day_action(current):
        return result

    regime = (trading_ctx.get("market_environment") or {}).get("regime", "震荡")
    flow = trading_ctx.get("capital_flow") or {}
    flow_label = flow.get("flow_trend_label", "数据缺失")
    unrealized = risk.get("unrealized_pnl_pct")
    stop_p, take_p = _pick_stop_take_prices(context, dashboard)

    main_op = "持有不动"
    if risk.get("deep_loss_triggered"):
        main_op = "减仓30%或止损出局"
    elif risk.get("take_profit_triggered"):
        main_op = "部分止盈30%或移动止损"
    elif regime == "偏弱" or flow_label == "持续流出":
        main_op = "减仓20%-30%"
    elif "流入" in str(flow_label) and regime == "偏强":
        main_op = "持有不动或回踩小幅加仓10%"

    stop_text = f"{stop_p:.2f} 元" if stop_p else f"浮亏 {DEEP_LOSS_PCT}% 或跌破 MA20"
    take_text = f"{take_p:.2f} 元" if take_p else (
        f"浮盈 +{TAKE_PROFIT_PCT}% 或前高压力"
        if risk.get("take_profit_triggered")
        else "反弹至压力位分批减仓"
    )

    pos["next_day_action"] = (
        f"明天主操作：{main_op}\n"
        f"具体执行价位：止损价 {stop_text}，止盈/减仓价 {take_text}\n"
        f"操作理由：大盘{regime}；个股资金流{flow_label}；"
        f"持仓浮盈浮亏 {unrealized if unrealized is not None else 'N/A'}%"
    )
    result.dashboard = dashboard
    return result
