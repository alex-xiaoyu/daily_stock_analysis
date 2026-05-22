# -*- coding: utf-8 -*-
"""每日选股：下一交易日 + 外围市场（美股 / 港股 / 亚洲主要指数）环境。"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timezone, timedelta
from typing import Any, Dict, List, Optional

from data_provider.base import DataFetcherManager
from src.config import Config, get_config
from src.core.trading_calendar import get_effective_trading_date, get_market_now, get_next_trading_date
from src.services.daily_picks_regime import MarketRegime

logger = logging.getLogger(__name__)

_CN_TZ = timezone(timedelta(hours=8))

_OVERSEAS_INDEX_HINTS = {
    "us": ("标普", "S&P", "SPX", "道琼斯", "道指", "纳斯达克", "纳指", "NASDAQ", "500"),
    "hk": ("恒生", "国企", "HANG SENG", "HSI", "恒生科技"),
    "asia": ("日经", "Nikkei", "225", "KOSPI", "韩国", "台湾", "加权", "TWSE", "新加坡", "STI", "富时"),
}


@dataclass
class DailyPicksGlobalContext:
    """面向下一交易日的全球环境快照。"""

    target_trade_date: date
    as_of_cn: datetime
    cn_bar_date: date
    indices: List[Dict[str, Any]] = field(default_factory=list)
    us_median_chg: Optional[float] = None
    hk_median_chg: Optional[float] = None
    asia_median_chg: Optional[float] = None
    global_sentiment: Optional[float] = None
    overlay_lines: List[str] = field(default_factory=list)
    allow_despite_cn_weak: bool = False

    @property
    def target_trade_date_str(self) -> str:
        return self.target_trade_date.strftime("%Y-%m-%d")

    def format_overseas_section(self) -> str:
        if not self.indices and not self.overlay_lines:
            return "- 外围指数：暂未能拉取（不阻断选股，仅少一项参考）"
        lines = [
            f"- **目标交易日**: {self.target_trade_date_str}（报告生成于 {self.as_of_cn.strftime('%Y-%m-%d %H:%M')} 北京时间）",
            f"- **A股技术面基准日**: {self.cn_bar_date} 收盘（已走完的 K 线）",
        ]
        if self.global_sentiment is not None:
            lines.append(f"- **外围综合情绪**: {self.global_sentiment:+.2f}%（美股/港股/亚洲加权）")
        lines.extend(self.overlay_lines)
        if self.indices:
            lines.append("- **外围主要指数（最新可得行情）**:")
            for row in self.indices:
                name = row.get("name") or row.get("code") or "-"
                pct = row.get("change_pct")
                region = row.get("region", "")
                pct_s = f"{pct:+.2f}%" if pct is not None else "N/A"
                lines.append(f"  - [{region}] {name}: {pct_s}")
        return "\n".join(lines)


def global_context_enabled(cfg: Optional[Config] = None) -> bool:
    """DAILY_PICKS_INCLUDE_GLOBAL 与 DAILY_PICKS_USE_GLOBAL_CONTEXT 二选一兼容。"""
    c = cfg or get_config()
    if hasattr(c, "daily_picks_include_global"):
        return bool(c.daily_picks_include_global)
    return bool(getattr(c, "daily_picks_use_global_context", True))


def _safe_chg(item: Dict[str, Any]) -> Optional[float]:
    try:
        v = item.get("change_pct")
        if v is None:
            return None
        return float(v)
    except (TypeError, ValueError):
        return None


def _pick_indices(region: str, raw: List[Dict[str, Any]], limit: int = 3) -> List[Dict[str, Any]]:
    hints = _OVERSEAS_INDEX_HINTS.get(region, ())
    picked: List[Dict[str, Any]] = []
    for item in raw:
        name = str(item.get("name") or "")
        if any(h in name for h in hints):
            row = dict(item)
            row["region"] = region.upper()
            picked.append(row)
    if not picked:
        for item in raw[:limit]:
            row = dict(item)
            row["region"] = region.upper()
            picked.append(row)
    return picked[:limit]


def _median(values: List[float]) -> Optional[float]:
    if not values:
        return None
    values = sorted(values)
    mid = len(values) // 2
    if len(values) % 2:
        return values[mid]
    return (values[mid - 1] + values[mid]) / 2


def _fetch_asia_indices_via_akshare() -> List[Dict[str, Any]]:
    """尝试拉取亚洲主要指数现货（日经 / 韩股 / 台股等）。"""
    try:
        import akshare as ak
    except ImportError:
        return []

    rows: List[Dict[str, Any]] = []
    for func_name in ("index_global_spot_em", "stock_hk_index_spot_em"):
        try:
            fn = getattr(ak, func_name, None)
            if fn is None:
                continue
            df = fn()
            if df is None or df.empty:
                continue
            name_col = "名称" if "名称" in df.columns else df.columns[0]
            pct_col = None
            for cand in ("涨跌幅", "涨跌", "change_pct"):
                if cand in df.columns:
                    pct_col = cand
                    break
            if pct_col is None:
                continue
            hints = _OVERSEAS_INDEX_HINTS["asia"]
            for _, row in df.iterrows():
                name = str(row.get(name_col, ""))
                if not any(h in name for h in hints):
                    continue
                try:
                    pct = float(row[pct_col])
                except (TypeError, ValueError):
                    pct = None
                rows.append({"name": name, "change_pct": pct, "region": "ASIA"})
            if rows:
                return rows[:4]
        except Exception as exc:
            logger.debug("[每日选股] 亚洲指数 %s 失败: %s", func_name, exc)
    return rows


def build_daily_picks_global_context(
    fetcher: Optional[DataFetcherManager] = None,
    *,
    cn_regime: MarketRegime = MarketRegime.UNKNOWN,
) -> DailyPicksGlobalContext:
    """拉取美股/港股/亚洲指数，并计算外围情绪与弱市放宽。"""
    fetcher = fetcher or DataFetcherManager()
    as_of = get_market_now("cn")
    target = get_next_trading_date("cn")
    cn_bar = get_effective_trading_date("cn")

    ctx = DailyPicksGlobalContext(
        target_trade_date=target,
        as_of_cn=as_of,
        cn_bar_date=cn_bar,
    )

    buckets: Dict[str, List[float]] = {"us": [], "hk": [], "asia": []}

    for region in ("us", "hk"):
        try:
            data = fetcher.get_main_indices(region=region) or []
            for row in _pick_indices(region, data):
                ctx.indices.append(row)
                chg = _safe_chg(row)
                if chg is not None:
                    buckets[region].append(chg)
        except Exception as exc:
            logger.warning("[每日选股] 外围指数 %s 失败: %s", region, exc)
            ctx.overlay_lines.append(f"- 外围 {region.upper()} 指数拉取失败: {exc}")

    for row in _fetch_asia_indices_via_akshare():
        ctx.indices.append(row)
        chg = _safe_chg(row)
        if chg is not None:
            buckets["asia"].append(chg)

    ctx.us_median_chg = _median(buckets["us"])
    ctx.hk_median_chg = _median(buckets["hk"])
    ctx.asia_median_chg = _median(buckets["asia"])

    parts: List[float] = []
    weights: List[float] = []
    if ctx.us_median_chg is not None:
        parts.append(ctx.us_median_chg)
        weights.append(0.4)
    if ctx.hk_median_chg is not None:
        parts.append(ctx.hk_median_chg)
        weights.append(0.3)
    if ctx.asia_median_chg is not None:
        parts.append(ctx.asia_median_chg)
        weights.append(0.3)
    if parts and weights:
        wsum = sum(weights)
        ctx.global_sentiment = round(sum(p * w for p, w in zip(parts, weights)) / wsum, 2)

    global_ok = ctx.global_sentiment is not None and ctx.global_sentiment > -0.8
    us_ok = ctx.us_median_chg is not None and ctx.us_median_chg > -0.8
    hk_ok = ctx.hk_median_chg is not None and ctx.hk_median_chg > -0.8
    asia_ok = ctx.asia_median_chg is not None and ctx.asia_median_chg > -0.8

    if cn_regime == MarketRegime.WEAK:
        if global_ok or us_ok or hk_ok or asia_ok:
            ctx.allow_despite_cn_weak = True
            ctx.overlay_lines.append(
                "- **弱市放宽**: A股偏弱但外围（美/港/亚）未共振大跌，"
                f"仍生成面向 **{ctx.target_trade_date_str}** 的双表扫描"
            )
        else:
            ctx.overlay_lines.append(
                "- **弱市一致**: A股与外围均偏弱；保守表从严，强势表仅作观察"
            )
    elif cn_regime == MarketRegime.STRONG:
        ctx.overlay_lines.append("- **环境**: A股偏强，外围作辅助确认")
    else:
        ctx.overlay_lines.append("- **环境**: A股震荡，结合外围波动制定轻仓计划")

    return ctx
