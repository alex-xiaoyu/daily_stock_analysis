# -*- coding: utf-8 -*-
"""
每日选股（量化过滤 + 多因子排序）。

设计原则：
- 复用 StockTrendAnalyzer 与项目内置交易纪律
- 模式预设：winrate / balanced / opportunity / conservative（见 daily_picks_regime）
- 大盘三档 + 板块归属强度 + 主力资金流硬过滤（可配置）
"""

from __future__ import annotations

import logging
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

import pandas as pd

from data_provider.base import (
    DataFetcherManager,
    is_bse_code,
    is_kc_cy_stock,
    is_st_stock,
    normalize_stock_code,
)
from src.config import Config, get_config
from src.services.daily_picks_filters import (
    DailyPicksFilterContext,
    build_daily_picks_filter_context,
    passes_fund_flow_filter,
    passes_sector_filter,
)
from src.services.daily_picks_fetch import (
    SpotMarketSnapshot,
    build_watchlist_spot_fallback,
    fetch_a_share_spot_market,
    resolve_a_share_spot_columns,
    spot_has_turnover_column,
    validate_spot_market_quality,
    unwrap_daily_dataframe,
)
from src.services.daily_picks_action_plan import (
    build_tomorrow_action_plan,
    plan_entry_stop_from_plan,
)
from src.services.daily_picks_regime import (
    DailyPicksRuntime,
    MarketRegime,
    resolve_daily_picks_runtime,
    resolve_momentum_runtime,
)
from src.stock_analyzer import BuySignal, StockTrendAnalyzer, TrendStatus

logger = logging.getLogger(__name__)

_RISK_NAME_PATTERN = re.compile(r"退|退市|暂停", re.I)

# 板块：main=沪深主板，cyb=创业板(300/301)，star=科创板(688) — 默认不限制
_VALID_BOARDS = frozenset({"main", "cyb", "star"})


def classify_a_share_board(code: str) -> str:
    """返回 main / cyb / star / other。"""
    c = normalize_stock_code(code)
    if c.startswith(("688", "689")):
        return "star"
    if c.startswith(("300", "301")):
        return "cyb"
    if c.startswith(("600", "601", "603", "605", "000", "001", "002", "003")):
        return "main"
    return "other"


def parse_market_boards(raw: str) -> Set[str]:
    if not raw or not str(raw).strip():
        return set()
    selected = {
        part.strip().lower()
        for part in str(raw).split(",")
        if part.strip().lower() in _VALID_BOARDS
    }
    return selected


def _is_chinext_board(code: str) -> bool:
    return classify_a_share_board(code) == "cyb"


@dataclass
class DailyPickCandidate:
    """通过硬过滤后的候选标的。"""

    code: str
    name: str
    signal_score: int
    buy_signal: str
    trend_status: str
    bias_ma5: float
    volume_ratio_5d: float
    today_change_pct: float = 0.0
    turnover_rate: float = 0.0
    amount_yi: float = 0.0
    signal_reasons: List[str] = field(default_factory=list)
    risk_factors: List[str] = field(default_factory=list)
    entry_hint: str = ""
    stop_hint: str = ""
    tomorrow_action: str = ""
    tomorrow_plan_detail: str = ""
    ref_close: float = 0.0
    inflow_5d: float = 0.0
    composite_score: float = 0.0
    is_new_pick: bool = False
    holding_style: str = "短线/波段（1–5 日）"
    pick_track: str = "winrate"

    def to_markdown_row(self, rank: int) -> str:
        reasons = "；".join(self.signal_reasons[:2]) if self.signal_reasons else "-"
        risks = "；".join(self.risk_factors[:2]) if self.risk_factors else "见技术面"
        new_flag = "🆕" if self.is_new_pick else ""
        return (
            f"| {rank} | {self.code} | {self.name}{new_flag} | {self.composite_score:.1f} | "
            f"{self.signal_score} | {self.buy_signal} | {self.bias_ma5:+.2f}% | "
            f"{self.volume_ratio_5d:.2f} | {self.today_change_pct:+.2f}% | "
            f"{self.inflow_5d/1e8:.2f}亿 | {reasons} | {risks} | "
            f"{self.tomorrow_action or self.entry_hint or '-'} | {self.stop_hint or '-'} |"
        )

    def to_momentum_markdown_row(self, rank: int) -> str:
        reasons = "；".join(self.signal_reasons[:2]) if self.signal_reasons else "-"
        risks = "；".join(self.risk_factors[:2]) if self.risk_factors else "高位波动，严禁追涨"
        action = self.tomorrow_action or self.entry_hint or "-"
        return (
            f"| {rank} | {self.code} | {self.name} | {self.today_change_pct:+.2f}% | "
            f"{self.bias_ma5:+.2f}% | {self.volume_ratio_5d:.2f} | {self.signal_score} | "
            f"{self.turnover_rate:.2f}% | {action} | {reasons} | {risks} |"
        )


@dataclass
class DailyPicksDualResult:
    """双表选股结果：保守推荐 + 强势观察。"""

    winrate: List[DailyPickCandidate]
    momentum: List[DailyPickCandidate]
    filter_ctx: DailyPicksFilterContext
    winrate_passed: int = 0
    momentum_passed: int = 0


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        if value is None or (isinstance(value, float) and pd.isna(value)):
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _parse_code_set(raw: str) -> Set[str]:
    if not raw or not str(raw).strip():
        return set()
    return {normalize_stock_code(part.strip()) for part in str(raw).split(",") if part.strip()}


def _atr_pct(df: pd.DataFrame, period: int = 14) -> float:
    if df is None or len(df) < period + 2:
        return 3.0
    work = df.sort_values("date").tail(period + 1)
    high = pd.to_numeric(work["high"], errors="coerce")
    low = pd.to_numeric(work["low"], errors="coerce")
    close = pd.to_numeric(work["close"], errors="coerce")
    prev = close.shift(1)
    tr = pd.concat(
        [(high - low), (high - prev).abs(), (low - prev).abs()],
        axis=1,
    ).max(axis=1)
    atr = float(tr.mean())
    last = float(close.iloc[-1])
    if last <= 0:
        return 3.0
    return atr / last * 100


def _adaptive_bias_bounds(
    df: pd.DataFrame,
    rt: DailyPicksRuntime,
) -> Tuple[float, float]:
    if not rt.use_atr_bias:
        return rt.max_bias, rt.min_bias
    atrp = _atr_pct(df)
    half = max(1.8, min(4.5, atrp * 0.9))
    return half, -half


def _passes_volume_trend(df: pd.DataFrame) -> bool:
    if "volume" not in df.columns or len(df) < 12:
        return True
    vol = pd.to_numeric(df["volume"], errors="coerce").tail(10)
    if vol.isna().all():
        return True
    v5 = float(vol.tail(5).mean())
    v10 = float(vol.mean())
    if v10 <= 0:
        return True
    ratio = v5 / v10
    return 0.85 <= ratio <= 1.85


def _today_gain_cap(code: str, rt: DailyPicksRuntime) -> float:
    """创业板 ±20% 用较高涨幅上限；主板用主板上限。"""
    if _is_chinext_board(code):
        return rt.max_today_gain_kc_cy
    return rt.max_today_gain


def load_liquidity_universe(
    *,
    universe_size: int,
    min_amount_yi: float,
    min_turnover_pct: float,
    watchlist: Sequence[str],
    mode: str,
    blacklist: Set[str],
    whitelist: Set[str],
    market_boards: Set[str],
    fetcher: Optional[DataFetcherManager] = None,
    require_full_spot: bool = True,
    min_spot_rows: int = 1500,
) -> Tuple[pd.DataFrame, SpotMarketSnapshot]:
    mode = (mode or "liquidity").strip().lower()
    logger.info("[每日选股] 拉取全市场现货行情（候选池模式=%s）...", mode)
    spot_snap: SpotMarketSnapshot

    def _is_spot_quality_abort(exc: BaseException) -> bool:
        msg = str(exc)
        return any(
            token in msg
            for token in ("中止", "降级", "完整性", "无换手率", "无参考价值", "不可用")
        )

    try:
        spot_snap = fetch_a_share_spot_market()
        validate_spot_market_quality(
            spot_snap,
            require_full=require_full_spot,
            min_spot_rows=min_spot_rows,
            min_turnover_pct=min_turnover_pct,
            universe_mode=mode,
        )
        df = spot_snap.df
    except RuntimeError as exc:
        if _is_spot_quality_abort(exc):
            raise
        if mode != "watchlist":
            raise RuntimeError(
                "无法获取全市场 A 股现货行情。每日选股基于大盘流动性与技术面筛选下一交易日候选，"
                "不会改用 STOCK_LIST 或持仓列表。请检查网络/代理或交易时段后重试；"
                "仅本地调试可设 DAILY_PICKS_UNIVERSE_MODE=watchlist"
            ) from exc
        logger.warning("[每日选股] 全市场现货失败，watchlist 模式降级自选股: %s", exc)
        df = build_watchlist_spot_fallback(list(watchlist), fetcher=fetcher)
        if df is None or df.empty:
            raise RuntimeError(
                "无法获取 A 股现货行情，且 watchlist 模式下降级行情为空；请稍后重试"
            ) from exc
        spot_snap = SpotMarketSnapshot(
            df=df,
            source="自选股降级",
            has_turnover=spot_has_turnover_column(df),
        )
    except Exception as exc:
        if mode == "watchlist":
            logger.warning("[每日选股] 全市场现货失败，watchlist 模式降级自选股: %s", exc)
            df = build_watchlist_spot_fallback(list(watchlist), fetcher=fetcher)
            if df is None or df.empty:
                raise RuntimeError(
                    "无法获取 A 股现货行情，且 watchlist 模式下降级行情为空；请稍后重试"
                ) from exc
            spot_snap = SpotMarketSnapshot(
                df=df,
                source="自选股降级",
                has_turnover=spot_has_turnover_column(df),
            )
        else:
            raise RuntimeError(
                "无法获取全市场 A 股现货行情。每日选股基于大盘流动性与技术面筛选下一交易日候选，"
                "不会改用 STOCK_LIST 或持仓列表。请检查网络/代理或交易时段后重试；"
                "仅本地调试可设 DAILY_PICKS_UNIVERSE_MODE=watchlist"
            ) from exc

    code_col, name_col, pct_col, amount_col, turnover_col = resolve_a_share_spot_columns(df)

    work = df.copy()
    work["_code"] = work[code_col].astype(str).map(normalize_stock_code)
    work["_name"] = work[name_col].astype(str)
    work["_pct"] = pd.to_numeric(work[pct_col], errors="coerce")
    work["_amount"] = pd.to_numeric(work[amount_col], errors="coerce")
    if turnover_col:
        work["_turnover"] = pd.to_numeric(work[turnover_col], errors="coerce")
    else:
        logger.warning(
            "[每日选股] 现货数据源无换手率列，跳过 min_turnover_pct 过滤（仍按成交额构建候选池）"
        )
        work["_turnover"] = 0.0

    work = work[work["_code"].str.len() == 6]
    work = work[~work["_code"].apply(is_bse_code)]
    work = work[~work["_name"].apply(is_st_stock)]
    work = work[~work["_name"].str.contains(_RISK_NAME_PATTERN)]

    if market_boards:
        work = work[
            work["_code"].apply(
                lambda c: classify_a_share_board(str(c)) in market_boards
            )
        ]

    if blacklist:
        work = work[~work["_code"].isin(blacklist)]

    if min_amount_yi > 0:
        work = work[work["_amount"] >= min_amount_yi * 1e8]
    if min_turnover_pct > 0 and turnover_col:
        work = work[work["_turnover"] >= min_turnover_pct]

    watchlist_norm = [normalize_stock_code(c) for c in watchlist if c]

    if whitelist:
        work = work[work["_code"].isin(whitelist)]
    elif mode == "watchlist":
        work = work[work["_code"].isin(watchlist_norm)]
    else:
        # liquidity / hybrid：均按全市场成交额取 Top N（hybrid 不再合并 STOCK_LIST）
        work = work.nlargest(universe_size, "_amount")

    board_note = ",".join(sorted(market_boards)) if market_boards else "全部A股(除北交所)"
    logger.info(
        "[每日选股] 候选池 %d 只 (mode=%s, 板块=%s, 现货=%s)",
        len(work),
        mode,
        board_note,
        spot_snap.source,
    )
    return work, spot_snap


def _passes_momentum_trigger(today_pct: float, bias: float) -> bool:
    """当日涨幅或乖离达到强势阈值之一即可进入观察表（略低于 5% 以覆盖启动段）。"""
    return today_pct >= 4.0 or abs(bias) >= 4.0


def _passes_momentum_structure(result: Any, rt: DailyPicksRuntime) -> bool:
    if not (result.ma5 > result.ma10 > 0):
        return False
    bias = result.bias_ma5
    if bias != bias or bias is None:
        return False
    if bias > rt.max_bias or bias < rt.min_bias:
        return False
    if result.volume_ratio_5d < rt.min_volume_ratio:
        return False
    if result.signal_score < rt.min_score:
        return False
    if result.trend_status in (TrendStatus.STRONG_BEAR, TrendStatus.BEAR):
        return False
    return True


def _passes_trend_filters(
    result: Any,
    *,
    min_score: int,
    max_bias: float,
    min_bias: float,
    min_volume_ratio: float,
) -> bool:
    if result.trend_status not in (TrendStatus.STRONG_BULL, TrendStatus.BULL):
        return False
    if not (result.ma5 > result.ma10 > result.ma20 > 0):
        return False
    bias = result.bias_ma5
    if bias != bias or bias is None:
        return False
    if bias > max_bias or bias < min_bias:
        return False
    if result.volume_ratio_5d < min_volume_ratio:
        return False
    if result.signal_score < min_score:
        return False
    if result.buy_signal not in (BuySignal.STRONG_BUY, BuySignal.BUY):
        return False
    return True


def _build_entry_stop_hints(result: Any, rt: DailyPicksRuntime) -> Tuple[str, str]:
    entry_parts: List[str] = []
    if result.support_ma5 and result.ma5 > 0:
        entry_parts.append(f"回踩 MA5 附近 ({result.ma5:.2f})")
    elif result.support_ma10 and result.ma10 > 0:
        entry_parts.append(f"回踩 MA10 附近 ({result.ma10:.2f})")
    elif result.ma5 > 0:
        entry_parts.append(f"贴近 MA5 ({result.ma5:.2f})，不追高")
    entry = "；".join(entry_parts) if entry_parts else "分批低吸，禁止追涨"

    stop_level = result.ma10 if result.ma10 > 0 else result.ma20
    stop = (
        f"跌破 MA10 ({stop_level:.2f}) 或亏损超 3% 减仓"
        if stop_level > 0
        else "跌破近期平台或亏损超 3% 止损"
    )
    if rt.regime == MarketRegime.WEAK:
        stop = f"{stop}；弱市宜更紧止损"
    return entry, stop


def _compute_composite_scores(
    candidates: List[DailyPickCandidate],
    rt: DailyPicksRuntime,
) -> None:
    if not candidates:
        return
    max_flow = max(abs(c.inflow_5d) for c in candidates) or 1.0
    max_bias = max(abs(c.bias_ma5) for c in candidates) or rt.max_bias or 3.0
    w_t = rt.sort_weight_tech
    w_f = rt.sort_weight_flow
    w_b = rt.sort_weight_bias
    total_w = w_t + w_f + w_b or 1.0

    for pick in candidates:
        tech = pick.signal_score / 100.0
        flow_n = max(0.0, pick.inflow_5d) / max_flow if pick.inflow_5d > 0 else 0.0
        bias_n = 1.0 - min(1.0, abs(pick.bias_ma5) / max(max_bias, 0.1))
        pick.composite_score = round(
            100.0 * (w_t * tech + w_f * flow_n + w_b * bias_n) / total_w,
            1,
        )


def _analyze_one(
    code: str,
    name: str,
    spot_row: Dict[str, Any],
    fetcher: DataFetcherManager,
    analyzer: StockTrendAnalyzer,
    rt: DailyPicksRuntime,
    filter_ctx: DailyPicksFilterContext,
    daily_cache: Dict[str, pd.DataFrame],
) -> Optional[DailyPickCandidate]:
    today_pct = _safe_float(spot_row.get("_pct"))
    turnover = _safe_float(spot_row.get("_turnover"))
    if today_pct > _today_gain_cap(code, rt):
        return None
    if turnover > rt.max_turnover_pct > 0:
        return None

    try:
        if code in daily_cache:
            df = daily_cache[code]
        else:
            raw = fetcher.get_daily_data(code, days=90)
            df = unwrap_daily_dataframe(raw)
            daily_cache[code] = df
    except Exception as exc:
        logger.debug("[每日选股] %s 日线失败: %s", code, exc)
        return None

    if df is None or df.empty or len(df) < 30:
        return None

    if rt.require_volume_trend and not _passes_volume_trend(df):
        return None

    max_bias, min_bias = _adaptive_bias_bounds(df, rt)
    result = analyzer.analyze(df, code)
    if not _passes_trend_filters(
        result,
        min_score=rt.min_score,
        max_bias=max_bias,
        min_bias=min_bias,
        min_volume_ratio=rt.min_volume_ratio,
    ):
        return None

    if not passes_sector_filter(code, filter_ctx, fetcher=fetcher):
        return None

    flow_ok, flow_score, inflow_nd = passes_fund_flow_filter(code, filter_ctx)
    if not flow_ok:
        return None

    entry, stop = _build_entry_stop_hints(result, rt)
    plan = build_tomorrow_action_plan(
        result,
        df=df,
        today_change_pct=today_pct,
        track="winrate",
        regime=rt.regime,
    )
    entry, stop = plan_entry_stop_from_plan(plan)
    return DailyPickCandidate(
        code=code,
        name=name or code,
        signal_score=int(result.signal_score),
        buy_signal=result.buy_signal.value,
        trend_status=result.trend_status.value,
        bias_ma5=float(result.bias_ma5),
        volume_ratio_5d=float(result.volume_ratio_5d),
        today_change_pct=today_pct,
        turnover_rate=turnover,
        amount_yi=_safe_float(spot_row.get("_amount")) / 1e8,
        signal_reasons=list(result.signal_reasons[:4]),
        risk_factors=list(result.risk_factors[:4]),
        entry_hint=entry,
        stop_hint=stop,
        tomorrow_action=plan.to_table_cell(),
        tomorrow_plan_detail=plan.to_detail_block(code, name or code),
        ref_close=plan.ref_close,
        inflow_5d=flow_score,
        holding_style=rt.holding_style,
        pick_track="winrate",
    )


def _analyze_one_momentum(
    code: str,
    name: str,
    spot_row: Dict[str, Any],
    fetcher: DataFetcherManager,
    analyzer: StockTrendAnalyzer,
    rt: DailyPicksRuntime,
    daily_cache: Dict[str, pd.DataFrame],
) -> Optional[DailyPickCandidate]:
    today_pct = _safe_float(spot_row.get("_pct"))
    turnover = _safe_float(spot_row.get("_turnover"))
    if today_pct > _today_gain_cap(code, rt):
        return None
    if turnover > rt.max_turnover_pct > 0:
        return None

    try:
        if code in daily_cache:
            df = daily_cache[code]
        else:
            raw = fetcher.get_daily_data(code, days=90)
            df = unwrap_daily_dataframe(raw)
            daily_cache[code] = df
    except Exception as exc:
        logger.debug("[每日选股/momentum] %s 日线失败: %s", code, exc)
        return None

    if df is None or df.empty or len(df) < 30:
        return None

    result = analyzer.analyze(df, code)
    bias = float(result.bias_ma5)
    if not _passes_momentum_trigger(today_pct, bias):
        return None
    if not _passes_momentum_structure(result, rt):
        return None

    risks = list(result.risk_factors[:3])
    risks.append("⚠️ 强势表：须按翌日跳空纪律执行，禁止空泛观望")
    plan = build_tomorrow_action_plan(
        result,
        df=df,
        today_change_pct=today_pct,
        track="momentum",
        regime=rt.regime,
    )
    entry, stop = plan_entry_stop_from_plan(plan)
    return DailyPickCandidate(
        code=code,
        name=name or code,
        signal_score=int(result.signal_score),
        buy_signal=result.buy_signal.value,
        trend_status=result.trend_status.value,
        bias_ma5=bias,
        volume_ratio_5d=float(result.volume_ratio_5d),
        today_change_pct=today_pct,
        turnover_rate=turnover,
        amount_yi=_safe_float(spot_row.get("_amount")) / 1e8,
        signal_reasons=list(result.signal_reasons[:3]) or ["当日强势"],
        risk_factors=risks[:4],
        entry_hint=entry,
        stop_hint=stop,
        tomorrow_action=plan.to_table_cell(),
        tomorrow_plan_detail=plan.to_detail_block(code, name or code),
        ref_close=plan.ref_close,
        inflow_5d=0.0,
        holding_style=rt.holding_style,
        pick_track="momentum",
    )


def _scan_universe(
    cfg: Config,
    fctx: DailyPicksFilterContext,
    *,
    fetcher: DataFetcherManager,
    rt_winrate: DailyPicksRuntime,
    rt_momentum: Optional[DailyPicksRuntime],
    previous_codes: Set[str],
    allow_winrate: bool,
) -> DailyPicksDualResult:
    trend = StockTrendAnalyzer()
    blacklist = _parse_code_set(getattr(cfg, "daily_picks_blacklist", "") or "")
    whitelist = _parse_code_set(getattr(cfg, "daily_picks_whitelist", "") or "")
    market_boards = parse_market_boards(getattr(cfg, "daily_picks_market_boards", "") or "")

    universe, spot_snap = load_liquidity_universe(
        universe_size=int(getattr(cfg, "daily_picks_universe_size", 400)),
        min_amount_yi=float(getattr(cfg, "daily_picks_min_amount_yi", 0.5)),
        min_turnover_pct=float(getattr(cfg, "daily_picks_min_turnover_pct", 0.3)),
        watchlist=cfg.stock_list or [],
        mode=str(getattr(cfg, "daily_picks_universe_mode", "hybrid")),
        blacklist=blacklist,
        whitelist=whitelist,
        market_boards=market_boards,
        fetcher=fetcher,
        require_full_spot=getattr(cfg, "daily_picks_require_full_spot", True),
        min_spot_rows=int(getattr(cfg, "daily_picks_min_spot_rows", 1500)),
    )
    fctx.spot_source = spot_snap.source
    fctx.spot_has_turnover = spot_snap.has_turnover

    workers = max(1, int(getattr(cfg, "daily_picks_workers", 2)))
    rows = [row.to_dict() for _, row in universe.iterrows()]
    daily_cache: Dict[str, pd.DataFrame] = {}
    winrate_list: List[DailyPickCandidate] = []
    momentum_list: List[DailyPickCandidate] = []
    dual = rt_momentum is not None

    def _task(row: Dict[str, Any]) -> Tuple[Optional[DailyPickCandidate], Optional[DailyPickCandidate]]:
        code = str(row.get("_code", ""))
        name = str(row.get("_name", ""))
        if not code:
            return None, None
        w_pick = None
        if allow_winrate:
            w_pick = _analyze_one(
                code, name, row, fetcher, trend, rt_winrate, fctx, daily_cache
            )
        m_pick = None
        if dual and rt_momentum is not None:
            m_pick = _analyze_one_momentum(
                code, name, row, fetcher, trend, rt_momentum, daily_cache
            )
        return w_pick, m_pick

    logger.info(
        "[每日选股] 双表扫描 regime=%s workers=%d 池=%d winrate=%s momentum=%s",
        fctx.regime.value,
        workers,
        len(rows),
        allow_winrate,
        dual,
    )
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(_task, row): row for row in rows}
        done = 0
        for fut in as_completed(futures):
            done += 1
            if done % 100 == 0:
                logger.info("[每日选股] 已扫描 %d/%d", done, len(rows))
            try:
                w_pick, m_pick = fut.result()
            except Exception as exc:
                logger.debug("[每日选股] 扫描异常: %s", exc)
                continue
            if w_pick is not None:
                if w_pick.code not in previous_codes:
                    w_pick.is_new_pick = True
                winrate_list.append(w_pick)
            if m_pick is not None:
                if m_pick.code not in previous_codes:
                    m_pick.is_new_pick = True
                momentum_list.append(m_pick)

    _compute_composite_scores(winrate_list, rt_winrate)
    winrate_list.sort(key=lambda p: p.composite_score, reverse=True)
    if dual and rt_momentum is not None:
        _compute_composite_scores(momentum_list, rt_momentum)
        momentum_list.sort(
            key=lambda p: (p.today_change_pct, p.volume_ratio_5d, p.composite_score),
            reverse=True,
        )

    logger.info(
        "[每日选股] 保守表 %d 只，强势观察 %d 只",
        len(winrate_list),
        len(momentum_list),
    )
    return DailyPicksDualResult(
        winrate=winrate_list,
        momentum=momentum_list,
        filter_ctx=fctx,
        winrate_passed=len(winrate_list),
        momentum_passed=len(momentum_list),
    )


def run_dual_daily_selection(
    config: Optional[Config] = None,
    *,
    fetcher: Optional[DataFetcherManager] = None,
    filter_ctx: Optional[DailyPicksFilterContext] = None,
    previous_codes: Optional[Set[str]] = None,
) -> DailyPicksDualResult:
    """双表：保守推荐（winrate 预设）+ 强势观察（momentum 预设）。"""
    cfg = config or get_config()
    fetcher = fetcher or DataFetcherManager()
    fctx = filter_ctx or build_daily_picks_filter_context(cfg, fetcher=fetcher)

    conservative_mode = (
        getattr(cfg, "daily_picks_conservative_mode", None) or "balanced"
    ).strip().lower()
    rt_winrate = resolve_daily_picks_runtime(
        cfg,
        regime=fctx.regime,
        market_note=fctx.market_note,
        market_allowed=fctx.market_allowed,
        mode_override=conservative_mode,
    )
    fctx.runtime = rt_winrate
    rt_momentum = resolve_momentum_runtime(
        cfg,
        regime=fctx.regime,
        market_note=fctx.market_note,
    )

    allow_winrate = fctx.market_allowed or not rt_winrate.require_market
    prev = previous_codes or set()
    return _scan_universe(
        cfg,
        fctx,
        fetcher=fetcher,
        rt_winrate=rt_winrate,
        rt_momentum=rt_momentum,
        previous_codes=prev,
        allow_winrate=allow_winrate,
    )


def run_daily_selection(
    config: Optional[Config] = None,
    *,
    fetcher: Optional[DataFetcherManager] = None,
    filter_ctx: Optional[DailyPicksFilterContext] = None,
    previous_codes: Optional[Set[str]] = None,
) -> Tuple[List[DailyPickCandidate], DailyPicksFilterContext]:
    """执行量化过滤并返回按综合分降序的候选列表（未截断 Top N）。"""
    cfg = config or get_config()
    if getattr(cfg, "daily_picks_dual_table", True):
        dual = run_dual_daily_selection(
            cfg,
            fetcher=fetcher,
            filter_ctx=filter_ctx,
            previous_codes=previous_codes,
        )
        return dual.winrate, dual.filter_ctx

    fetcher = fetcher or DataFetcherManager()
    rt = resolve_daily_picks_runtime(cfg)
    fctx = filter_ctx or build_daily_picks_filter_context(cfg, fetcher=fetcher, runtime=rt)
    rt = fctx.runtime or rt
    allow = fctx.market_allowed or not rt.require_market
    if not allow:
        logger.info("[每日选股] 大盘过滤未通过: %s，今日不选股", fctx.market_note)
        return [], fctx

    prev = previous_codes or set()
    dual = _scan_universe(
        cfg,
        fctx,
        fetcher=fetcher,
        rt_winrate=rt,
        rt_momentum=None,
        previous_codes=prev,
        allow_winrate=True,
    )
    return dual.winrate, fctx


def take_top_picks(
    candidates: Sequence[DailyPickCandidate],
    top_n: int,
) -> List[DailyPickCandidate]:
    return list(candidates[: max(0, top_n)])
