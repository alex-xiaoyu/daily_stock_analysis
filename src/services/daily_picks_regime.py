# -*- coding: utf-8 -*-
"""每日选股：市场阶段识别与模式预设（胜率/平衡/机会/保守）。"""

from __future__ import annotations

import os
from dataclasses import dataclass
from enum import Enum
from typing import Any, Dict, Optional, Tuple

import pandas as pd

from src.config import Config


class MarketRegime(str, Enum):
    """大盘三档：强市 / 震荡 / 弱市。"""

    STRONG = "strong"
    CONSOLIDATION = "consolidation"
    WEAK = "weak"
    UNKNOWN = "unknown"


@dataclass
class DailyPicksRuntime:
    """一次选股生效的运行时参数（模式预设 + 阶段自适应）。"""

    mode: str
    regime: MarketRegime
    market_allowed: bool
    market_note: str

    min_score: int = 60
    max_bias: float = 3.0
    min_bias: float = -3.0
    min_volume_ratio: float = 0.8
    max_today_gain: float = 7.0
    max_today_gain_kc_cy: float = 12.0
    max_turnover_pct: float = 25.0
    top_n: int = 8

    require_market: bool = False
    require_sector: bool = False
    require_sector_strict: bool = True
    require_fund_flow: bool = False
    fund_flow_days: int = 5
    min_inflow_nd: float = 0.0

    use_atr_bias: bool = False
    require_volume_trend: bool = False
    sort_weight_tech: float = 0.5
    sort_weight_flow: float = 0.3
    sort_weight_bias: float = 0.2
    holding_style: str = "短线/波段（1–5 日）"

    fail_open: bool = False
    sector_top_pct: float = 0.35


MODE_PRESETS: Dict[str, Dict[str, Any]] = {
    "winrate": {
        "min_score": 68,
        "max_bias": 2.8,
        "min_bias": -3.0,
        "min_volume_ratio": 0.85,
        "max_today_gain": 6.5,
        "max_today_gain_kc_cy": 10.0,
        "max_turnover_pct": 18.0,
        "top_n": 6,
        "require_market": True,
        "require_sector": True,
        "require_sector_strict": True,
        "require_fund_flow": True,
        "fund_flow_days": 3,
        "min_inflow_nd": 0.0,
        "use_atr_bias": True,
        "require_volume_trend": True,
        "sort_weight_tech": 0.5,
        "sort_weight_flow": 0.3,
        "sort_weight_bias": 0.2,
        "holding_style": "短线（1–3 日）",
    },
    "balanced": {
        # 平衡实用：保留多头+乖离纪律，大盘/板块/资金作参考而非硬挡（见 REQUIRE_* 默认 false）
        "min_score": 58,
        "max_bias": 5.0,
        "min_bias": -4.0,
        "min_volume_ratio": 0.8,
        "max_today_gain": 9.5,
        "max_today_gain_kc_cy": 19.0,
        "max_turnover_pct": 28.0,
        "top_n": 8,
        "require_market": False,
        "require_sector": False,
        "require_sector_strict": False,
        "require_fund_flow": False,
        "fund_flow_days": 5,
        "min_inflow_nd": 0.0,
        "use_atr_bias": False,
        "require_volume_trend": False,
    },
    "momentum": {
        "min_score": 55,
        "max_bias": 12.0,
        "min_bias": -6.0,
        "min_volume_ratio": 0.7,
        "max_today_gain": 9.8,
        "max_today_gain_kc_cy": 19.5,
        "max_turnover_pct": 40.0,
        "top_n": 6,
        "require_market": False,
        "require_sector": False,
        "require_sector_strict": False,
        "require_fund_flow": False,
        "fund_flow_days": 5,
        "min_inflow_nd": 0.0,
        "use_atr_bias": False,
        "require_volume_trend": False,
        "sort_weight_tech": 0.35,
        "sort_weight_flow": 0.25,
        "sort_weight_bias": 0.4,
        "holding_style": "翌日分歧/回踩观察（高风险，勿追涨）",
    },
    "opportunity": {
        "min_score": 62,
        "max_bias": 3.5,
        "min_bias": -3.5,
        "min_volume_ratio": 0.8,
        "max_today_gain": 7.5,
        "max_today_gain_kc_cy": 12.0,
        "max_turnover_pct": 25.0,
        "top_n": 10,
        "require_market": True,
        "require_sector": False,
        "require_fund_flow": False,
        "fund_flow_days": 5,
    },
    "conservative": {
        "min_score": 72,
        "max_bias": 2.5,
        "min_bias": -2.5,
        "min_volume_ratio": 0.9,
        "max_today_gain": 5.5,
        "max_today_gain_kc_cy": 9.0,
        "max_turnover_pct": 15.0,
        "top_n": 5,
        "require_market": True,
        "require_sector": True,
        "require_sector_strict": True,
        "require_fund_flow": True,
        "fund_flow_days": 5,
        "min_inflow_nd": 0.0,
        "use_atr_bias": True,
        "require_volume_trend": True,
    },
}


REGIME_TUNING: Dict[MarketRegime, Dict[str, Any]] = {
    MarketRegime.STRONG: {
        "min_score_delta": -2,
        "max_bias_delta": 0.5,
        "market_allowed": True,
    },
    MarketRegime.CONSOLIDATION: {
        "min_score_delta": 0,
        "max_bias_delta": 0.0,
        "market_allowed": True,
    },
    MarketRegime.WEAK: {
        "min_score_delta": 2,
        "max_bias_delta": -0.3,
        "market_allowed": True,
    },
    MarketRegime.UNKNOWN: {
        "min_score_delta": 2,
        "max_bias_delta": -0.3,
        "market_allowed": True,
    },
}


def detect_market_regime(
    index_df: Optional[pd.DataFrame],
    *,
    weak_decline_pct: float = 1.5,
    range_low: float = -2.0,
    range_high: float = 3.0,
) -> Tuple[MarketRegime, str, bool]:
    """
    识别大盘阶段并判断是否允许选股。

    Returns:
        (regime, note, market_allowed)
    """
    if index_df is None or index_df.empty or "close" not in index_df.columns:
        return MarketRegime.UNKNOWN, "指数数据不足", True

    work = index_df.sort_values("date").reset_index(drop=True)
    if len(work) < 20:
        return MarketRegime.UNKNOWN, "指数样本不足", True

    close = pd.to_numeric(work["close"], errors="coerce")
    ma5 = float(close.rolling(5).mean().iloc[-1])
    ma20 = float(close.rolling(20).mean().iloc[-1])
    today_chg = 0.0
    if len(close) >= 2 and close.iloc[-2] > 0:
        today_chg = (float(close.iloc[-1]) - float(close.iloc[-2])) / float(close.iloc[-2]) * 100
    last5_chg = 0.0
    if len(close) >= 6 and close.iloc[-6] > 0:
        last5_chg = (float(close.iloc[-1]) - float(close.iloc[-6])) / float(close.iloc[-6]) * 100

    if ma5 > ma20 and last5_chg > 1.0:
        return MarketRegime.STRONG, f"强市(MA5>MA20, 近5日{last5_chg:+.2f}%)", True

    if range_low <= last5_chg <= range_high:
        return MarketRegime.CONSOLIDATION, f"震荡市(近5日{last5_chg:+.2f}%)", True

    if ma5 < ma20 and today_chg <= -abs(weak_decline_pct):
        return (
            MarketRegime.WEAK,
            f"弱市(MA5<MA20且当日{today_chg:+.2f}%)",
            False,
        )

    if ma5 < ma20:
        return MarketRegime.WEAK, f"偏弱(MA5<MA20, 近5日{last5_chg:+.2f}%)", False

    if ma5 > ma20:
        return MarketRegime.CONSOLIDATION, f"温和多头(MA5>MA20, 近5日{last5_chg:+.2f}%)", True

    return MarketRegime.CONSOLIDATION, "环境中性", True


def _apply_cfg_numeric_overrides(rt: DailyPicksRuntime, cfg: Config) -> DailyPicksRuntime:
    """`.env` 数值项覆盖模式预设（便于 balanced + 自定义阈值）。"""
    mapping = {
        "min_score": "daily_picks_min_score",
        "max_bias": "daily_picks_max_bias",
        "min_bias": "daily_picks_min_bias",
        "min_volume_ratio": "daily_picks_min_volume_ratio",
        "max_today_gain": "daily_picks_max_today_gain",
        "max_today_gain_kc_cy": "daily_picks_max_today_gain_kc_cy",
        "max_turnover_pct": "daily_picks_max_turnover_pct",
        "top_n": "daily_picks_top_n",
        "fund_flow_days": "daily_picks_fund_flow_days",
        "min_inflow_nd": "daily_picks_min_inflow_5d",
        "sector_top_pct": "daily_picks_sector_top_pct",
    }
    for rt_field, cfg_attr in mapping.items():
        if hasattr(cfg, cfg_attr):
            setattr(rt, rt_field, getattr(cfg, cfg_attr))

    env_macro = {
        "require_market": "DAILY_PICKS_REQUIRE_MARKET_UPTREND",
        "require_sector": "DAILY_PICKS_REQUIRE_SECTOR_STRENGTH",
        "require_fund_flow": "DAILY_PICKS_REQUIRE_FUND_FLOW",
        "require_volume_trend": "DAILY_PICKS_REQUIRE_VOLUME_TREND",
    }
    for rt_field, env_key in env_macro.items():
        raw = os.getenv(env_key)
        if raw is not None and str(raw).strip() != "":
            setattr(rt, rt_field, str(raw).strip().lower() in ("1", "true", "yes", "on"))
    return rt


def resolve_daily_picks_runtime(
    cfg: Config,
    *,
    regime: Optional[MarketRegime] = None,
    market_note: str = "",
    market_allowed: Optional[bool] = None,
    mode_override: Optional[str] = None,
) -> DailyPicksRuntime:
    """根据 DAILY_PICKS_MODE 与大盘阶段生成运行时参数。"""
    mode = (mode_override or getattr(cfg, "daily_picks_mode", None) or "balanced").strip().lower()
    if mode == "custom":
        preset: Dict[str, Any] = {}
    else:
        preset = dict(MODE_PRESETS.get(mode, MODE_PRESETS["balanced"]))

    regime = regime or MarketRegime.UNKNOWN
    tuning = REGIME_TUNING.get(regime, REGIME_TUNING[MarketRegime.UNKNOWN])

    allowed = market_allowed if market_allowed is not None else bool(tuning.get("market_allowed", True))
    if getattr(cfg, "daily_picks_require_market_uptrend", False) and regime == MarketRegime.WEAK:
        allowed = False

    return DailyPicksRuntime(
        mode=mode,
        regime=regime,
        market_allowed=allowed,
        market_note=market_note or regime.value,
        min_score=int(preset.get("min_score", getattr(cfg, "daily_picks_min_score", 60)))
        + int(tuning.get("min_score_delta", 0)),
        max_bias=float(preset.get("max_bias", getattr(cfg, "daily_picks_max_bias", 3.0)))
        + float(tuning.get("max_bias_delta", 0)),
        min_bias=float(preset.get("min_bias", getattr(cfg, "daily_picks_min_bias", -3.0))),
        min_volume_ratio=float(
            preset.get("min_volume_ratio", getattr(cfg, "daily_picks_min_volume_ratio", 0.8))
        ),
        max_today_gain=float(
            preset.get("max_today_gain", getattr(cfg, "daily_picks_max_today_gain", 7.0))
        ),
        max_today_gain_kc_cy=float(
            preset.get(
                "max_today_gain_kc_cy",
                getattr(cfg, "daily_picks_max_today_gain_kc_cy", 12.0),
            )
        ),
        max_turnover_pct=float(
            preset.get("max_turnover_pct", getattr(cfg, "daily_picks_max_turnover_pct", 25.0))
        ),
        top_n=int(preset.get("top_n", getattr(cfg, "daily_picks_top_n", 8))),
        require_market=bool(
            preset.get("require_market", getattr(cfg, "daily_picks_require_market_uptrend", False))
        ),
        require_sector=bool(
            preset.get("require_sector", getattr(cfg, "daily_picks_require_sector_strength", False))
        ),
        require_sector_strict=bool(preset.get("require_sector_strict", True)),
        require_fund_flow=bool(
            preset.get("require_fund_flow", getattr(cfg, "daily_picks_require_fund_flow", False))
        ),
        fund_flow_days=int(
            preset.get("fund_flow_days", getattr(cfg, "daily_picks_fund_flow_days", 5))
        ),
        min_inflow_nd=float(
            preset.get("min_inflow_nd", getattr(cfg, "daily_picks_min_inflow_5d", 0.0))
        ),
        use_atr_bias=bool(
            preset.get("use_atr_bias", getattr(cfg, "daily_picks_use_atr_bias", False))
        ),
        require_volume_trend=bool(
            preset.get(
                "require_volume_trend",
                getattr(cfg, "daily_picks_require_volume_trend", False),
            )
        ),
        sort_weight_tech=float(
            preset.get("sort_weight_tech", getattr(cfg, "daily_picks_sort_weight_tech", 0.5))
        ),
        sort_weight_flow=float(
            preset.get("sort_weight_flow", getattr(cfg, "daily_picks_sort_weight_flow", 0.3))
        ),
        sort_weight_bias=float(
            preset.get("sort_weight_bias", getattr(cfg, "daily_picks_sort_weight_bias", 0.2))
        ),
        holding_style=str(preset.get("holding_style", "短线/波段（1–5 日）")),
        fail_open=getattr(cfg, "daily_picks_fail_open", True),
        sector_top_pct=float(getattr(cfg, "daily_picks_sector_top_pct", 0.35)),
    )
    return _apply_cfg_numeric_overrides(rt, cfg)


def resolve_momentum_runtime(
    cfg: Config,
    *,
    regime: Optional[MarketRegime] = None,
    market_note: str = "",
) -> DailyPicksRuntime:
    """强势观察表专用运行时（不受大盘禁选影响）。"""
    rt = resolve_daily_picks_runtime(
        cfg,
        regime=regime,
        market_note=market_note,
        market_allowed=True,
        mode_override="momentum",
    )
    rt.require_market = False
    rt.require_sector = False
    rt.require_fund_flow = False
    rt.top_n = int(getattr(cfg, "daily_picks_momentum_top_n", 6))
    return rt
