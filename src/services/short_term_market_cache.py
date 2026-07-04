# -*- coding: utf-8 -*-
"""短线复盘：按交易日缓存大盘数据（全量预拉 + 运行时切片），后续逻辑只读本地。"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

from data_provider.base import DataFetcherManager

logger = logging.getLogger(__name__)
_CN_TZ = timezone(timedelta(hours=8))
_CACHE_VERSION = 3
_LEGACY_CACHE_VERSION = 2


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def market_snapshot_dir() -> Path:
    d = _repo_root() / "data" / "short_term_market"
    d.mkdir(parents=True, exist_ok=True)
    return d


def market_snapshot_path(bar_date: str) -> Path:
    return market_snapshot_dir() / f"{bar_date.strip()[:10]}.json"


def market_spot_csv_path(bar_date: str) -> Path:
    return market_snapshot_dir() / f"{bar_date.strip()[:10]}.spot.csv.gz"


def load_market_snapshot(bar_date: str) -> Optional[Dict[str, Any]]:
    path = market_snapshot_path(bar_date)
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return None
        if raw.get("bar_date") != bar_date.strip()[:10]:
            return None
        return raw
    except Exception as exc:
        logger.warning("[ShortTerm] 读取大盘缓存失败 %s: %s", path, exc)
        return None


def save_market_snapshot(payload: Dict[str, Any]) -> Path:
    bar_date = str(payload.get("bar_date") or "").strip()[:10]
    if not bar_date:
        raise ValueError("market snapshot missing bar_date")
    path = market_snapshot_path(bar_date)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    logger.info("[ShortTerm] 大盘快照已缓存 %s", path)
    return path


def is_full_market_bundle(snap: Optional[Dict[str, Any]]) -> bool:
    if not snap:
        return False
    if int(snap.get("cache_version") or 0) < _CACHE_VERSION:
        return False
    return str(snap.get("bundle") or "").lower() == "full"


def slice_market_snapshot(
    snap: Dict[str, Any],
    *,
    limit_pool_n: int,
    hot_stocks_n: int,
    sector_n: int,
) -> Dict[str, Any]:
    """从全量缓存切出运行时所需条数，避免复盘阶段再打外网。"""
    out = dict(snap)
    rankings = snap.get("sector_rankings") or {}
    out["limit_up_pool"] = list(snap.get("limit_up_pool") or [])[: max(0, limit_pool_n)]
    out["hot_stocks"] = list(snap.get("hot_stocks") or [])[: max(0, hot_stocks_n)]
    out["sector_rankings"] = {
        "top": list(rankings.get("top") or [])[: max(0, sector_n)],
        "bottom": list(rankings.get("bottom") or [])[: max(0, sector_n)],
    }
    out["runtime_slice"] = {
        "limit_pool_n": limit_pool_n,
        "hot_stocks_n": hot_stocks_n,
        "sector_n": sector_n,
        "from_bundle": is_full_market_bundle(snap),
    }
    return out


def load_spot_market(bar_date: str) -> Optional[pd.DataFrame]:
    """读取预拉取的全市场现货（若存在）。"""
    snap = load_market_snapshot(bar_date)
    if not snap:
        return None
    meta = snap.get("spot_market") or {}
    rel = str(meta.get("path") or "").strip()
    if not rel:
        return None
    path = market_snapshot_dir() / rel
    if not path.is_file():
        path = market_spot_csv_path(bar_date)
    if not path.is_file():
        return None
    try:
        return pd.read_csv(path, compression="gzip")
    except Exception as exc:
        logger.warning("[ShortTerm] 读取全市场现货失败 %s: %s", path, exc)
        return None


def save_spot_market_df(bar_date: str, df: pd.DataFrame) -> Path:
    path = market_spot_csv_path(bar_date)
    df.to_csv(path, index=False, compression="gzip")
    logger.info("[ShortTerm] 全市场现货已缓存 %s（%d 行）", path, len(df))
    return path


def _sector_tuple_to_dict(rankings: Any) -> Optional[Dict[str, List[Dict[str, Any]]]]:
    if rankings is None:
        return None
    if isinstance(rankings, dict) and "top" in rankings:
        return {
            "top": list(rankings.get("top") or []),
            "bottom": list(rankings.get("bottom") or []),
        }
    if isinstance(rankings, tuple) and len(rankings) == 2:
        return {"top": list(rankings[0] or []), "bottom": list(rankings[1] or [])}
    return None


def sector_dict_to_tuple(data: Optional[Dict[str, Any]]) -> Optional[Tuple[List[Dict], List[Dict]]]:
    if not data:
        return None
    return (list(data.get("top") or []), list(data.get("bottom") or []))


def _prefetch_limits_from_config(config: Any) -> Tuple[int, int, int, bool]:
    limit_n = int(getattr(config, "short_term_market_prefetch_limit_pool_n", 500))
    hot_n = int(getattr(config, "short_term_market_prefetch_hot_n", 100))
    sector_n = int(getattr(config, "short_term_market_prefetch_sector_n", 30))
    include_spot = bool(getattr(config, "short_term_market_prefetch_spot", True))
    return limit_n, hot_n, sector_n, include_spot


def fetch_market_snapshot(
    fetcher: DataFetcherManager,
    bar_date: str,
    *,
    limit_pool_n: int = 30,
    hot_stocks_n: int = 20,
    sector_n: int = 8,
    use_live_market_stats: bool = True,
) -> Dict[str, Any]:
    """从数据源拉取单日大盘快照（条数由参数控制）。"""
    from src.core.trading_calendar import get_effective_trading_date
    from src.services.market_turnover_history import (
        patch_market_stats_amount,
        resolve_total_amount_yi_for_bar_date,
    )

    bar_date = bar_date.strip()[:10]
    bar_yyyymmdd = bar_date.replace("-", "")
    fetched_at = datetime.now(_CN_TZ).isoformat(timespec="seconds")
    today_bd = get_effective_trading_date("cn").strftime("%Y-%m-%d")

    market_stats = None
    if use_live_market_stats and bar_date == today_bd:
        try:
            market_stats = fetcher.get_market_stats()
        except Exception as exc:
            logger.warning("[ShortTerm] 市场统计失败: %s", exc)
    elif use_live_market_stats:
        logger.info(
            "[ShortTerm] bar=%s 非当前交易日，跳过 live market_stats，改用交易所历史成交额",
            bar_date,
        )

    if market_stats is None and use_live_market_stats:
        resolved = resolve_total_amount_yi_for_bar_date(bar_date, prefer_exchange=True)
        yi = resolved.get("total_amount_yi")
        if yi is not None:
            market_stats = {"total_amount": yi, "total_amount_source": resolved.get("source")}

    if market_stats is not None:
        market_stats = patch_market_stats_amount(bar_date, market_stats, fetched_at)

    limit_rows: List[Dict[str, Any]] = []
    try:
        limit_rows = fetcher.get_limit_up_pool(date=bar_yyyymmdd, n=limit_pool_n) or []
    except Exception as exc:
        logger.warning("[ShortTerm] 涨停池失败: %s", exc)

    hot_rows: List[Dict[str, Any]] = []
    try:
        hot_rows = fetcher.get_hot_stocks(n=hot_stocks_n, date=bar_yyyymmdd) or []
    except Exception as exc:
        logger.warning("[ShortTerm] 热股榜失败: %s", exc)

    rankings_raw = None
    try:
        rankings_raw = fetcher.get_sector_rankings(n=sector_n)
    except Exception as exc:
        logger.warning("[ShortTerm] 板块排行失败: %s", exc)

    return {
        "cache_version": _LEGACY_CACHE_VERSION,
        "bar_date": bar_date,
        "fetched_at": fetched_at,
        "limit_pool_n": limit_pool_n,
        "hot_stocks_n": hot_stocks_n,
        "sector_n": sector_n,
        "use_live_market_stats": use_live_market_stats,
        "market_stats": market_stats,
        "limit_up_pool": limit_rows,
        "hot_stocks": hot_rows,
        "sector_rankings": _sector_tuple_to_dict(rankings_raw),
    }


def fetch_full_market_bundle(
    fetcher: DataFetcherManager,
    bar_date: str,
    *,
    limit_pool_n: int = 500,
    hot_stocks_n: int = 100,
    sector_n: int = 30,
    use_live_market_stats: bool = True,
    include_spot: bool = True,
    cache_enabled: bool = True,
) -> Dict[str, Any]:
    """
    一次性拉取并落盘「完整大盘包」：涨跌统计 + 全量涨停池/热榜/板块 + 全市场现货。

    后续 `--short-term-review` / 评分逻辑只读本地并按需切片，不再重复打外网。
    """
    bar_date = bar_date.strip()[:10]
    logger.info(
        "[ShortTerm] 全量大盘预拉取 bar=%s limit=%d hot=%d sector=%d spot=%s",
        bar_date,
        limit_pool_n,
        hot_stocks_n,
        sector_n,
        include_spot,
    )
    snap = fetch_market_snapshot(
        fetcher,
        bar_date,
        limit_pool_n=limit_pool_n,
        hot_stocks_n=hot_stocks_n,
        sector_n=sector_n,
        use_live_market_stats=use_live_market_stats,
    )
    snap["cache_version"] = _CACHE_VERSION
    snap["bundle"] = "full"
    snap["prefetch"] = {
        "limit_pool_n": limit_pool_n,
        "hot_stocks_n": hot_stocks_n,
        "sector_n": sector_n,
        "include_spot": include_spot,
    }

    if include_spot:
        try:
            from src.services.daily_picks_fetch import fetch_a_share_spot_market

            spot_snap = fetch_a_share_spot_market()
            spot_path = save_spot_market_df(bar_date, spot_snap.df)
            snap["spot_market"] = {
                "path": spot_path.name,
                "rows": int(len(spot_snap.df)),
                "source": spot_snap.source,
                "has_turnover": bool(spot_snap.has_turnover),
                "columns": [str(c) for c in spot_snap.df.columns],
            }
        except Exception as exc:
            logger.warning("[ShortTerm] 全市场现货预拉取失败: %s", exc)
            snap["spot_market"] = {"error": str(exc)[:200]}

    if cache_enabled:
        save_market_snapshot(snap)
    logger.info(
        "[ShortTerm] 全量大盘包完成 limit=%d hot=%d sector_top=%d spot_rows=%s",
        len(snap.get("limit_up_pool") or []),
        len(snap.get("hot_stocks") or []),
        len((snap.get("sector_rankings") or {}).get("top") or []),
        (snap.get("spot_market") or {}).get("rows"),
    )
    return snap


def refresh_spot_market_only(
    bar_date: str,
    *,
    config: Any = None,
) -> Dict[str, Any]:
    """仅补全/刷新全市场现货文件，不重拉涨停池/热榜/板块。"""
    bar_date = bar_date.strip()[:10]
    snap = load_market_snapshot(bar_date)
    if not snap:
        raise FileNotFoundError(f"缺少大盘 JSON，请先运行 --short-term-fetch-market: {bar_date}")

    if config is None:
        from src.config import get_config

        config = get_config()
    include_spot = bool(getattr(config, "short_term_market_prefetch_spot", True))
    if not include_spot:
        raise RuntimeError("SHORT_TERM_MARKET_PREFETCH_SPOT=false，已跳过现货预拉")

    from src.services.daily_picks_fetch import fetch_a_share_spot_market

    spot_snap = fetch_a_share_spot_market(force_network=True)
    spot_path = save_spot_market_df(bar_date, spot_snap.df)
    snap["spot_market"] = {
        "path": spot_path.name,
        "rows": int(len(spot_snap.df)),
        "source": spot_snap.source,
        "has_turnover": bool(spot_snap.has_turnover),
        "columns": [str(c) for c in spot_snap.df.columns],
    }
    save_market_snapshot(snap)
    logger.info(
        "[ShortTerm] 现货补拉完成 bar=%s rows=%d source=%s",
        bar_date,
        len(spot_snap.df),
        spot_snap.source,
    )
    return snap


def get_or_fetch_market_snapshot(
    fetcher: DataFetcherManager,
    bar_date: str,
    *,
    limit_pool_n: int = 30,
    hot_stocks_n: int = 20,
    sector_n: int = 8,
    use_live_market_stats: bool = True,
    force_refresh: bool = False,
    cache_enabled: bool = True,
    prefer_full_bundle: bool = True,
    config: Any = None,
) -> Tuple[Dict[str, Any], str]:
    """
    读取或拉取大盘快照。

    默认优先使用全量预拉包（``bundle=full``），运行时只切片，不再打外网。

    Returns:
        (snapshot_dict, source)  source 为 ``cache`` 或 ``network``
    """
    bar_date = bar_date.strip()[:10]
    if cache_enabled and not force_refresh:
        cached = load_market_snapshot(bar_date)
        if (
            cached
            and cached.get("limit_up_pool") is not None
            and cached.get("hot_stocks") is not None
        ):
            if is_full_market_bundle(cached):
                logger.info(
                    "[ShortTerm] 复用全量大盘缓存 bar=%s（%s）→ 切片 limit=%d hot=%d",
                    bar_date,
                    cached.get("fetched_at"),
                    limit_pool_n,
                    hot_stocks_n,
                )
                return (
                    slice_market_snapshot(
                        cached,
                        limit_pool_n=limit_pool_n,
                        hot_stocks_n=hot_stocks_n,
                        sector_n=sector_n,
                    ),
                    "cache",
                )
            logger.info("[ShortTerm] 复用大盘缓存 bar=%s（%s）", bar_date, cached.get("fetched_at"))
            return cached, "cache"

    if prefer_full_bundle:
        if config is None:
            from src.config import get_config

            config = get_config()
        p_limit, p_hot, p_sector, include_spot = _prefetch_limits_from_config(config)
        full = fetch_full_market_bundle(
            fetcher,
            bar_date,
            limit_pool_n=p_limit,
            hot_stocks_n=p_hot,
            sector_n=p_sector,
            use_live_market_stats=use_live_market_stats,
            include_spot=include_spot,
            cache_enabled=cache_enabled,
        )
        return (
            slice_market_snapshot(
                full,
                limit_pool_n=limit_pool_n,
                hot_stocks_n=hot_stocks_n,
                sector_n=sector_n,
            ),
            "network",
        )

    snap = fetch_market_snapshot(
        fetcher,
        bar_date,
        limit_pool_n=limit_pool_n,
        hot_stocks_n=hot_stocks_n,
        sector_n=sector_n,
        use_live_market_stats=use_live_market_stats,
    )
    if cache_enabled:
        save_market_snapshot(snap)
    return snap, "network"
