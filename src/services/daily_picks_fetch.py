# -*- coding: utf-8 -*-
"""每日选股：行情拉取重试与指数/现货降级。"""

from __future__ import annotations

import logging
import os
import random
import time
from dataclasses import dataclass
from typing import Callable, List, Optional, Tuple, TypeVar

import pandas as pd

from data_provider.base import DataFetcherManager, normalize_stock_code

logger = logging.getLogger(__name__)

T = TypeVar("T")

_DEFAULT_INDEX_EM = "sh000001"
# 与 data_provider/akshare_fetcher 全市场现货缓存 TTL 对齐
_AKSHARE_EM_CACHE_TTL = 1200
_DEFAULT_MIN_SPOT_ROWS = 1500


@dataclass(frozen=True)
class SpotMarketSnapshot:
    """全市场现货拉取结果（含数据源与字段完整性）。"""

    df: pd.DataFrame
    source: str
    has_turnover: bool


def spot_has_turnover_column(df: pd.DataFrame) -> bool:
    if df is None or df.empty:
        return False
    try:
        *_, turnover_col = resolve_a_share_spot_columns(df)
        return turnover_col is not None
    except RuntimeError:
        return False


def validate_spot_market_quality(
    snap: SpotMarketSnapshot,
    *,
    require_full: bool = True,
    min_spot_rows: int = _DEFAULT_MIN_SPOT_ROWS,
    min_turnover_pct: float = 0.0,
    universe_mode: str = "liquidity",
) -> None:
    """
    数据不全时中止选股，避免在降级行情上产出无意义结果。

    watchlist 模式允许小样本；liquidity/hybrid 要求全市场字段完整。
    """
    mode = (universe_mode or "liquidity").strip().lower()
    if mode == "watchlist":
        return

    raw = len(snap.df) if snap.df is not None else 0
    if not require_full:
        return

    degraded = (not snap.has_turnover) or ("新浪" in snap.source)
    if degraded:
        hint = (
            "请确保东财/efinance 行情可用（见 docs/daily-picks.md）；"
            "仅本地调试可设 DAILY_PICKS_REQUIRE_FULL_SPOT=false。"
        )
        if min_turnover_pct > 0 and not snap.has_turnover:
            raise RuntimeError(
                f"现货来源「{snap.source}」无换手率，无法应用 min_turnover 过滤，已中止。{hint}"
            )
        raise RuntimeError(
            f"现货已降级为「{snap.source}」（字段不全），全市场选股无参考价值，已中止。{hint}"
        )

    if raw < max(100, int(min_spot_rows)):
        raise RuntimeError(
            f"全市场现货仅 {raw} 条，低于完整性门槛 {min_spot_rows}，"
            "选股已中止。请开启 ENABLE_EASTMONEY_PATCH、降低 DAILY_PICKS_WORKERS/MAX_WORKERS 后重试。"
        )


def unwrap_daily_dataframe(result: object) -> Optional[pd.DataFrame]:
    """DataFetcherManager.get_daily_data 返回 (df, source)。"""
    if isinstance(result, tuple) and result:
        result = result[0]
    if isinstance(result, pd.DataFrame):
        return result
    return None


def retry_call(
    label: str,
    fn: Callable[[], T],
    *,
    retries: int = 3,
    base_sleep: float = 2.0,
) -> T:
    last_exc: Optional[Exception] = None
    for attempt in range(1, retries + 1):
        try:
            return fn()
        except Exception as exc:
            last_exc = exc
            logger.warning(
                "[每日选股] %s 失败 (%d/%d): %s",
                label,
                attempt,
                retries,
                exc,
            )
            if attempt < retries:
                time.sleep(base_sleep * attempt)
    assert last_exc is not None
    raise last_exc


def fetch_index_daily_df(
    symbol: str = _DEFAULT_INDEX_EM,
    *,
    days: int = 90,
) -> Optional[pd.DataFrame]:
    """拉取指数日线（东财指数接口，避免 sh000001 被当成平安银行）。"""

    def _load() -> pd.DataFrame:
        import akshare as ak

        df = ak.stock_zh_index_daily_em(symbol=symbol)
        if df is None or df.empty:
            raise RuntimeError(f"指数 {symbol} 行情为空")
        work = df.copy()
        if "date" not in work.columns:
            for col in work.columns:
                if "日期" in str(col) or str(col).lower() == "date":
                    work = work.rename(columns={col: "date"})
                    break
        if "close" not in work.columns:
            for col in work.columns:
                if "收盘" in str(col) or str(col).lower() == "close":
                    work = work.rename(columns={col: "close"})
                    break
        work["date"] = pd.to_datetime(work["date"], errors="coerce")
        work["close"] = pd.to_numeric(work["close"], errors="coerce")
        work = work.dropna(subset=["close"]).sort_values("date")
        if days > 0 and len(work) > days:
            work = work.tail(days)
        return work

    try:
        return retry_call(f"指数日线({symbol})", _load, retries=3)
    except Exception as exc:
        logger.warning("[每日选股] 指数日线失败，尝试 DataFetcher 兜底: %s", exc)
        try:
            fetcher = DataFetcherManager()
            raw = fetcher.get_daily_data(symbol, days=days)
            return unwrap_daily_dataframe(raw)
        except Exception as exc2:
            logger.warning("[每日选股] 指数兜底失败: %s", exc2)
            return None


def resolve_a_share_spot_columns(
    df: pd.DataFrame,
) -> Tuple[str, str, str, str, Optional[str]]:
    """
    统一东财/efinance/新浪/自选降级等不同现货表的列名。

    Returns:
        (code_col, name_col, pct_col, amount_col, turnover_col)
        turnover_col 为 None 时表示数据源无换手率（如新浪 stock_zh_a_spot），
        调用方应跳过换手率硬过滤。
    """
    if df is None or df.empty:
        raise RuntimeError("现货行情为空")

    def _pick_required(label: str, *candidates: str) -> str:
        for col in candidates:
            if col in df.columns:
                return col
        raise RuntimeError(
            f"现货行情列格式无法识别，缺少 {label} 列；"
            f"候选: {list(candidates)}；当前列: {list(df.columns)}"
        )

    def _pick_optional(*candidates: str) -> Optional[str]:
        for col in candidates:
            if col in df.columns:
                return col
        return None

    if "_code" in df.columns:
        return (
            "_code",
            _pick_required("name", "_name", "名称", "股票名称", "name"),
            _pick_required("pct", "_pct", "涨跌幅", "pct_chg"),
            _pick_required("amount", "_amount", "成交额", "amount"),
            _pick_optional("_turnover", "换手率", "turnover_rate", "turnover"),
        )

    return (
        _pick_required("code", "代码", "股票代码", "code", "symbol"),
        _pick_required("name", "名称", "股票名称", "name"),
        _pick_required("pct", "涨跌幅", "pct_chg"),
        _pick_required("amount", "成交额", "amount"),
        _pick_optional("换手率", "turnover_rate", "turnover"),
    )


def _apply_eastmoney_patch_if_enabled() -> None:
    """与主流程 AkshareFetcher 一致，降低东财 push2 被限流概率。"""
    try:
        from src.config import get_config

        if get_config().enable_eastmoney_patch:
            from src.patches.eastmoney_patch import eastmoney_patch

            eastmoney_patch()
    except Exception as exc:
        logger.debug("[每日选股] 东财补丁跳过: %s", exc)


def _reuse_akshare_realtime_cache() -> Optional[pd.DataFrame]:
    """复用 AkshareFetcher 已拉取的全市场东财表，避免重复打 push2。"""
    try:
        from data_provider import akshare_fetcher as ak_mod

        cache = getattr(ak_mod, "_realtime_cache", None)
        if not isinstance(cache, dict):
            return None
        df = cache.get("data")
        ts = float(cache.get("timestamp") or 0)
        ttl = float(cache.get("ttl") or _AKSHARE_EM_CACHE_TTL)
        if isinstance(df, pd.DataFrame) and not df.empty and time.time() - ts < ttl:
            logger.info(
                "[每日选股] 复用主流程东财全市场缓存（约 %ds 前）",
                int(time.time() - ts),
            )
            return df.copy()
    except Exception as exc:
        logger.debug("[每日选股] 读取东财缓存失败: %s", exc)
    return None


def _prefetch_akshare_em_cache() -> Optional[pd.DataFrame]:
    """拉取单只股票行情以触发 AkshareFetcher 全市场缓存刷新。"""
    try:
        from data_provider.akshare_fetcher import AkshareFetcher

        _apply_eastmoney_patch_if_enabled()
        AkshareFetcher().get_realtime_quote("000001")
        return _reuse_akshare_realtime_cache()
    except Exception as exc:
        logger.debug("[每日选股] 预热东财缓存失败: %s", exc)
    return None


def _spot_retries() -> int:
    try:
        return max(1, min(6, int(os.getenv("DAILY_PICKS_SPOT_RETRIES", "4"))))
    except (TypeError, ValueError):
        return 4


def fetch_a_share_spot_em() -> pd.DataFrame:
    """东财 A 股现货一览（补丁 + 缓存复用 + 重试）。"""

    _apply_eastmoney_patch_if_enabled()
    cached = _reuse_akshare_realtime_cache()
    if cached is not None:
        return cached

    def _load() -> pd.DataFrame:
        import akshare as ak

        time.sleep(random.uniform(1.0, 3.0))
        df = ak.stock_zh_a_spot_em()
        if df is None or df.empty:
            raise RuntimeError("东财现货行情为空")
        _store_akshare_realtime_cache(df)
        return df

    return retry_call(
        "东财现货行情",
        _load,
        retries=_spot_retries(),
        base_sleep=4.0,
    )


def _store_akshare_realtime_cache(df: pd.DataFrame) -> None:
    """写入 AkshareFetcher 模块缓存，供后续单股行情/选股共用。"""
    try:
        from data_provider import akshare_fetcher as ak_mod

        ak_mod._realtime_cache["data"] = df
        ak_mod._realtime_cache["timestamp"] = time.time()
    except Exception:
        pass


def fetch_a_share_spot_efinance() -> pd.DataFrame:
    """efinance 全市场现货（东财同源数据的备选通道）。"""

    def _load() -> pd.DataFrame:
        import efinance as ef

        from data_provider.efinance_fetcher import _ef_call_with_timeout

        _apply_eastmoney_patch_if_enabled()
        df = _ef_call_with_timeout(ef.stock.get_realtime_quotes)
        if df is None or df.empty:
            raise RuntimeError("efinance 现货行情为空")
        return df

    return retry_call("东财现货(efinance)", _load, retries=2, base_sleep=3.0)


def fetch_a_share_spot_sina() -> pd.DataFrame:
    """新浪 A 股现货一览（东财失败时的全市场备选）。"""

    def _load() -> pd.DataFrame:
        import akshare as ak

        df = ak.stock_zh_a_spot()
        if df is None or df.empty:
            raise RuntimeError("新浪现货行情为空")
        return df

    return retry_call("新浪现货行情", _load, retries=2, base_sleep=2.0)


def _load_spot_from_cache_or_prefetch() -> pd.DataFrame:
    df = _reuse_akshare_realtime_cache()
    if df is not None:
        return df
    warmed = _prefetch_akshare_em_cache()
    if warmed is not None:
        return warmed
    raise RuntimeError("东财缓存未命中且预热失败")


def fetch_a_share_spot_market() -> SpotMarketSnapshot:
    """
    拉取全市场 A 股现货，供每日选股流动性候选池使用。

    优先级：主流程缓存 → 东财 AkShare → efinance → 新浪。
    与 STOCK_LIST / 持仓无关；全部失败时不应降级为自选股列表。
    """
    errors: List[str] = []
    loaders: List[Tuple[str, Callable[[], pd.DataFrame]]] = [
        ("东财缓存", _load_spot_from_cache_or_prefetch),
        ("东财", fetch_a_share_spot_em),
        ("东财(efinance)", fetch_a_share_spot_efinance),
        ("新浪", fetch_a_share_spot_sina),
    ]
    for label, loader in loaders:
        try:
            df = loader()
            if df is not None and not df.empty:
                logger.info("[每日选股] 全市场现货来源: %s（%d 只）", label, len(df))
                if label.startswith("东财"):
                    _store_akshare_realtime_cache(df)
                return SpotMarketSnapshot(
                    df=df,
                    source=label,
                    has_turnover=spot_has_turnover_column(df),
                )
            errors.append(f"{label}: 返回空表")
        except Exception as exc:
            errors.append(f"{label}: {exc}")
    raise RuntimeError("全市场现货行情不可用: " + "; ".join(errors))


def build_watchlist_spot_fallback(
    watchlist: List[str],
    fetcher: Optional[DataFetcherManager] = None,
) -> pd.DataFrame:
    """仅 watchlist 模式：全市场现货失败时，用 STOCK_LIST 逐只拉行情拼候选池。"""
    fetcher = fetcher or DataFetcherManager()
    rows: List[dict] = []
    for raw in watchlist:
        code = normalize_stock_code(raw)
        if not code or len(code) != 6:
            continue
        try:
            quote = fetcher.get_realtime_quote(code)
        except Exception as exc:
            logger.debug("[每日选股] 自选行情 %s 失败: %s", code, exc)
            continue
        if quote is None:
            continue
        name = getattr(quote, "name", None) or getattr(quote, "stock_name", None) or code
        rows.append(
            {
                "_code": code,
                "_name": str(name),
                "_pct": float(getattr(quote, "change_pct", 0) or 0),
                "_amount": float(getattr(quote, "amount", 0) or 0),
                "_turnover": float(getattr(quote, "turnover_rate", 0) or 0),
            }
        )
    if not rows:
        return pd.DataFrame()
    logger.warning("[每日选股] 已降级为仅扫描自选股 %d 只（全市场行情不可用）", len(rows))
    return pd.DataFrame(rows)
