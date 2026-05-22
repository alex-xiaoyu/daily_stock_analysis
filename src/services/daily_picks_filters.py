# -*- coding: utf-8 -*-
"""每日选股：大盘 / 板块 / 主力资金流过滤（胜率优先，可配置）。"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple

import pandas as pd

from data_provider.base import DataFetcherManager
from src.config import Config, get_config
from src.services.daily_picks_fetch import fetch_index_daily_df
from src.services.daily_picks_global import (
    DailyPicksGlobalContext,
    build_daily_picks_global_context,
    global_context_enabled,
)
from src.services.action_plan_context import _normalize_board_name
from src.services.daily_picks_regime import (
    DailyPicksRuntime,
    MarketRegime,
    detect_market_regime,
    resolve_daily_picks_runtime,
)

logger = logging.getLogger(__name__)

_DEFAULT_INDEX_CODE = "sh000001"


@dataclass
class DailyPicksFilterContext:
    """一次选股运行共享的宏观过滤上下文。"""

    market_allowed: bool = True
    market_note: str = ""
    regime: MarketRegime = MarketRegime.UNKNOWN
    runtime: Optional[DailyPicksRuntime] = None
    strong_sector_names: Set[str] = field(default_factory=set)
    sector_fund_inflow_names: Set[str] = field(default_factory=set)
    sector_change_by_name: Dict[str, float] = field(default_factory=dict)
    filters_enabled: List[str] = field(default_factory=list)
    fail_open: bool = False
    spot_source: str = ""
    spot_has_turnover: bool = True
    _fund_flow_cache: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    _boards_cache: Dict[str, List[Dict[str, Any]]] = field(default_factory=dict)
    global_ctx: Optional[DailyPicksGlobalContext] = None

    def summary_line(self) -> str:
        flags = "、".join(self.filters_enabled) if self.filters_enabled else "仅个股技术面"
        mode = self.runtime.mode if self.runtime else "custom"
        regime = self.regime.value if self.regime else "unknown"
        spot = self.spot_source or "未记录"
        turnover = "有换手率" if self.spot_has_turnover else "无换手率"
        fail_note = "；缺失数据不放行" if not self.fail_open else "；缺失数据可放行"
        return (
            f"- 模式 `{mode}` / 大盘阶段 **{regime}**；现货 **{spot}**（{turnover}）{fail_note}；"
            f"宏观过滤: {flags}；结论: {self.market_note}"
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


def _load_industry_sector_changes() -> pd.DataFrame:
    from src.services.daily_picks_fetch import retry_call

    import akshare as ak

    df = retry_call("行业板块涨跌", lambda: ak.stock_board_industry_name_em())
    if df is None or df.empty:
        return pd.DataFrame()
    name_col = "板块名称" if "板块名称" in df.columns else None
    pct_col = "涨跌幅" if "涨跌幅" in df.columns else None
    if not name_col or not pct_col:
        return pd.DataFrame()
    work = df[[name_col, pct_col]].copy()
    work.columns = ["name", "change_pct"]
    work["change_pct"] = pd.to_numeric(work["change_pct"], errors="coerce")
    work = work.dropna(subset=["change_pct"])
    return work


def _build_strong_sector_names(
    sector_df: pd.DataFrame,
    *,
    top_pct: float,
    sector_fund_top: List[Dict[str, Any]],
) -> Tuple[Set[str], Set[str], Dict[str, float]]:
    change_by_name: Dict[str, float] = {}
    strong: Set[str] = set()
    fund_positive: Set[str] = set()

    if not sector_df.empty:
        sector_df = sector_df.sort_values("change_pct", ascending=False).reset_index(drop=True)
        n = len(sector_df)
        cut = max(1, int(n * max(0.05, min(top_pct, 1.0))))
        for _, row in sector_df.head(cut).iterrows():
            name = _normalize_board_name(row["name"])
            if name:
                strong.add(name)
                change_by_name[name] = float(row["change_pct"])

    for item in sector_fund_top or []:
        if not isinstance(item, dict):
            continue
        name = _normalize_board_name(item.get("name"))
        inflow = _safe_float(item.get("net_inflow"))
        if name and inflow is not None and inflow > 0:
            fund_positive.add(name)

    return strong, fund_positive, change_by_name


def build_daily_picks_filter_context(
    config: Optional[Config] = None,
    *,
    fetcher: Optional[DataFetcherManager] = None,
    runtime: Optional[DailyPicksRuntime] = None,
) -> DailyPicksFilterContext:
    """构建一次选股共用的宏观过滤上下文。"""
    cfg = config or get_config()
    fetcher = fetcher or DataFetcherManager()

    index_symbol = getattr(cfg, "daily_picks_market_index_code", _DEFAULT_INDEX_CODE) or _DEFAULT_INDEX_CODE
    regime = MarketRegime.UNKNOWN
    market_note = ""
    market_allowed = True
    try:
        index_df = fetch_index_daily_df(index_symbol, days=90)
        regime, market_note, market_allowed = detect_market_regime(
            index_df,
            weak_decline_pct=float(getattr(cfg, "daily_picks_market_weak_decline_pct", 1.5)),
            range_low=float(getattr(cfg, "daily_picks_market_range_low_pct", -2.0)),
            range_high=float(getattr(cfg, "daily_picks_market_range_high_pct", 3.0)),
        )
    except Exception as exc:
        logger.warning("[每日选股] 大盘指数识别失败: %s", exc)
        market_note = f"指数数据失败: {exc}"

    rt = runtime or resolve_daily_picks_runtime(
        cfg,
        regime=regime,
        market_note=market_note,
        market_allowed=market_allowed,
    )

    global_ctx: Optional[DailyPicksGlobalContext] = None
    if global_context_enabled(cfg):
        global_ctx = build_daily_picks_global_context(fetcher, cn_regime=regime)

    if rt.require_market and not market_allowed and global_ctx and global_ctx.allow_despite_cn_weak:
        market_allowed = True
        market_note = (
            f"{market_note}；外围未共振大跌，面向 {global_ctx.target_trade_date_str} 继续观察级扫描"
        )

    if rt.require_market and not market_allowed:
        market_allowed = False

    ctx = DailyPicksFilterContext(
        market_allowed=market_allowed,
        market_note=market_note,
        regime=regime,
        runtime=rt,
        fail_open=rt.fail_open,
        global_ctx=global_ctx,
    )

    if rt.require_market:
        ctx.filters_enabled.append("大盘")
    if rt.require_sector:
        ctx.filters_enabled.append("板块")
    if rt.require_fund_flow:
        ctx.filters_enabled.append("资金流")

    if not ctx.filters_enabled:
        ctx.market_note = market_note or "未启用宏观过滤"
        return ctx

    if rt.require_sector:
        sector_fund_top: List[Dict[str, Any]] = []
        try:
            from data_provider.fundamental_adapter import FundamentalAdapter

            adapter = FundamentalAdapter()
            sector_flow = adapter.get_capital_flow("000001", top_n=50)
            rankings = sector_flow.get("sector_rankings") if isinstance(sector_flow, dict) else {}
            if isinstance(rankings, dict):
                sector_fund_top = list(rankings.get("top") or [])
        except Exception as exc:
            logger.debug("[每日选股] 板块资金流榜失败: %s", exc)

        try:
            sector_df = _load_industry_sector_changes()
            strong, fund_pos, changes = _build_strong_sector_names(
                sector_df,
                top_pct=rt.sector_top_pct,
                sector_fund_top=sector_fund_top,
            )
            ctx.strong_sector_names = strong
            ctx.sector_fund_inflow_names = fund_pos
            ctx.sector_change_by_name = changes
        except Exception as exc:
            logger.warning("[每日选股] 板块涨跌榜失败: %s", exc)

    return ctx


def passes_sector_filter(
    code: str,
    ctx: DailyPicksFilterContext,
    *,
    fetcher: DataFetcherManager,
) -> bool:
    rt = ctx.runtime
    if not rt or not rt.require_sector:
        return True

    if code in ctx._boards_cache:
        boards = ctx._boards_cache[code]
    else:
        boards = fetcher.get_belong_boards(code)
        ctx._boards_cache[code] = boards

    if not boards:
        return ctx.fail_open

    for board in boards:
        if not isinstance(board, dict):
            continue
        name = _normalize_board_name(board.get("name"))
        if not name:
            continue

        in_top = name in ctx.strong_sector_names
        fund_ok = name in ctx.sector_fund_inflow_names
        change = ctx.sector_change_by_name.get(name)
        rising = change is not None and change > 0

        if rt.require_sector_strict:
            if in_top and (fund_ok or rising):
                return True
            if fund_ok and rising:
                return True
        else:
            if in_top or fund_ok or rising:
                return True

    return False


def _get_stock_fund_flow(
    code: str,
    ctx: DailyPicksFilterContext,
) -> Dict[str, Any]:
    if code in ctx._fund_flow_cache:
        return ctx._fund_flow_cache[code]

    payload: Dict[str, Any] = {}
    try:
        from data_provider.fundamental_adapter import FundamentalAdapter

        data = FundamentalAdapter().get_capital_flow(code)
        if isinstance(data, dict):
            payload = data.get("stock_flow") or {}
    except Exception as exc:
        logger.debug("[每日选股] %s 资金流失败: %s", code, exc)

    ctx._fund_flow_cache[code] = payload
    return payload


def passes_fund_flow_filter(
    code: str,
    ctx: DailyPicksFilterContext,
) -> Tuple[bool, float, float]:
    """返回 (通过, 用于排序的净流入分, 近N日净流入)。"""
    rt = ctx.runtime
    if not rt or not rt.require_fund_flow:
        flow = _get_stock_fund_flow(code, ctx)
        inflow_5d = _safe_float(flow.get("inflow_5d")) or 0.0
        return True, inflow_5d, inflow_5d

    flow = _get_stock_fund_flow(code, ctx)
    days = max(3, min(10, int(rt.fund_flow_days)))
    key = f"inflow_{days}d" if days != 5 else "inflow_5d"
    if days == 3:
        inflow_nd = _safe_float(flow.get("inflow_3d"))
    else:
        inflow_nd = _safe_float(flow.get(key)) or _safe_float(flow.get("inflow_5d"))
    main_1d = _safe_float(flow.get("main_net_inflow"))

    if inflow_nd is None and main_1d is None:
        return ctx.fail_open, 0.0, 0.0

    score_flow = inflow_nd if inflow_nd is not None else (main_1d or 0.0)
    if inflow_nd is not None:
        return inflow_nd >= rt.min_inflow_nd, score_flow, inflow_nd

    return (main_1d or 0.0) >= rt.min_inflow_nd, score_flow, main_1d or 0.0
