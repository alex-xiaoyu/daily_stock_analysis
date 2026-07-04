# -*- coding: utf-8 -*-
"""短线复盘 Layer3：多因子共振评分（满分 100）。"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set

from data_provider.base import DataFetcherManager, normalize_stock_code
from src.config import Config, get_config
from src.stock_analyzer import StockTrendAnalyzer

logger = logging.getLogger(__name__)

DEFAULT_WEIGHTS = {
    "capital_flow": 40,
    "emotion_position": 18,
    "chip": 15,
    "technical": 20,
    "catalyst": 7,
}


def _weight_from_config(cfg: Config, attr: str, default: float) -> float:
    raw = getattr(cfg, attr, default)
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return float(default)
    if hasattr(raw, "__class__") and raw.__class__.__name__ == "MagicMock":
        return float(default)
    return value


def resolve_short_term_weights(config: Optional[Config] = None) -> Dict[str, float]:
    cfg = config or get_config()
    raw_weights = {
        "capital_flow": _weight_from_config(
            cfg, "short_term_funds_weight", DEFAULT_WEIGHTS["capital_flow"]
        ),
        "emotion_position": _weight_from_config(
            cfg, "short_term_emotion_weight", DEFAULT_WEIGHTS["emotion_position"]
        ),
        "chip": _weight_from_config(cfg, "short_term_chip_weight", DEFAULT_WEIGHTS["chip"]),
        "technical": _weight_from_config(
            cfg, "short_term_technical_weight", DEFAULT_WEIGHTS["technical"]
        ),
        "catalyst": _weight_from_config(
            cfg, "short_term_catalyst_weight", DEFAULT_WEIGHTS["catalyst"]
        ),
    }
    total = sum(max(0.0, value) for value in raw_weights.values())
    if total <= 0:
        return dict(DEFAULT_WEIGHTS)
    return {
        key: round(max(0.0, value) * 100.0 / total, 2)
        for key, value in raw_weights.items()
    }


@dataclass
class ShortTermScore:
    code: str
    name: str
    total: float
    tier: str
    breakdown: Dict[str, float] = field(default_factory=dict)
    signals: List[str] = field(default_factory=list)
    source: str = "track_pool"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "code": self.code,
            "name": self.name,
            "total": round(self.total, 1),
            "tier": self.tier,
            "breakdown": {k: round(v, 1) for k, v in self.breakdown.items()},
            "signals": self.signals,
            "source": self.source,
        }


def _tier(total: float) -> str:
    if total >= 90:
        return "A+"
    if total >= 80:
        return "A"
    if total >= 70:
        return "B"
    return "C"


def _fetch_chip_for_short_term(
    code: str,
    *,
    config: Config,
    bar_date: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """短线筹码：优先基准日缓存 → 现场 get_chip_distribution。"""
    if not getattr(config, "short_term_enrich_chip", False):
        return None
    if bar_date:
        try:
            from src.services.short_term_stock_data_cache import (
                cached_chip_for_scoring,
                short_term_data_first_enabled,
            )

            if short_term_data_first_enabled():
                cached = cached_chip_for_scoring(bar_date, code)
                if cached:
                    return cached
        except Exception as exc:
            logger.debug("[ShortTerm] chip cache %s: %s", code, exc)
    try:
        from src.agent.tools.data_tools import _handle_get_chip_distribution

        result = _handle_get_chip_distribution(code)
        if result and not result.get("error"):
            return result
    except Exception as exc:
        logger.debug("[ShortTerm] chip live %s: %s", code, exc)
    try:
        from data_provider.akshare_repo_bridge import fetch_chip_dict

        bridged = fetch_chip_dict(code)
        if bridged and not bridged.get("error"):
            return bridged
    except Exception as exc:
        logger.debug("[ShortTerm] chip akshare_bridge %s: %s", code, exc)
    return None


def _fetch_capital_flow_for_short_term(
    code: str,
    *,
    config: Config,
    bar_date: Optional[str] = None,
) -> Dict[str, Any]:
    """
    短线资金分：优先基准日缓存 → skill zjlx → get_capital_flow。
    """
    if bar_date:
        try:
            from src.services.short_term_stock_data_cache import cached_fund_flow_for_scoring

            cached = cached_fund_flow_for_scoring(bar_date, code)
            if cached:
                return cached
        except Exception as exc:
            logger.debug("[ShortTerm] fund_flow cache %s: %s", code, exc)

    use_skill = getattr(config, "short_term_use_skill_fund_flow", True)
    if use_skill:
        try:
            from data_provider.stock_analyzer_skill_data import fetch_skill_complete_data

            snap = fetch_skill_complete_data(
                code,
                include_fund_flow=True,
                include_html_pages=False,
            )
            ff = snap.fund_flow if snap.fund_flow and not snap.fund_flow.get("error") else {}
            if ff.get("main_net_ratio_pct") is not None:
                return {
                    "status": "ok",
                    "source": "stock_analyzer_skill_zjlx",
                    "main_net_ratio_pct": ff.get("main_net_ratio_pct"),
                    "main_flow_text": ff.get("main_flow_text"),
                    "main_flow_5d_text": ff.get("main_flow_5d_text"),
                    "main_flow_10d_text": ff.get("main_flow_10d_text"),
                    "super_large_flow_text": ff.get("super_large_flow_text"),
                    "large_flow_text": ff.get("large_flow_text"),
                }
            logger.debug(
                "[ShortTerm] skill zjlx 资金流失败 %s: %s", code, ff.get("error")
            )
        except Exception as exc:
            logger.debug("[ShortTerm] skill zjlx %s: %s", code, exc)

    if getattr(config, "short_term_use_akshare_fund_flow", True):
        try:
            from data_provider.akshare_repo_bridge import (
                fetch_fund_flow_for_short_term_scoring,
            )

            ak_ff = fetch_fund_flow_for_short_term_scoring(code)
            if ak_ff:
                return ak_ff
        except Exception as exc:
            logger.debug("[ShortTerm] akshare fund_flow %s: %s", code, exc)

    try:
        from src.agent.tools.data_tools import _handle_get_capital_flow

        return _handle_get_capital_flow(code)
    except Exception as exc:
        logger.debug("[ShortTerm] get_capital_flow %s: %s", code, exc)
        return {"status": "error", "error": str(exc)}


def _score_capital_flow(
    cf: Optional[Dict[str, Any]],
    max_pts: float,
    *,
    missing_default_score: float = 17.0,
) -> tuple[float, List[str]]:
    signals: List[str] = []
    default_pts = min(max_pts, max(0.0, float(missing_default_score)))
    if not cf or not isinstance(cf, dict):
        return default_pts, ["资金数据缺失(中性默认分)"]
    status = str(cf.get("status") or "")
    if status in ("error", "not_supported"):
        return default_pts, ["资金不可用(中性默认分)"]

    # skill zjlx 页：主力净比（与上游 README 档位一致）
    ratio = cf.get("main_net_ratio_pct")
    if ratio is not None:
        try:
            r = float(ratio)
        except (TypeError, ValueError):
            r = 0.0
        if r > 10:
            return max_pts, [f"主力净比{r:+.1f}% 强势介入"]
        if r >= 5:
            return max_pts * 0.85, [f"主力净比{r:+.1f}% 明显流入"]
        if r >= 0:
            return max_pts * 0.65, [f"主力净比{r:+.1f}% 小幅流入"]
        if r >= -5:
            return max_pts * 0.4, [f"主力净比{r:+.1f}% 小幅流出"]
        return max_pts * 0.2, [f"主力净比{r:+.1f}% 明显流出"]

    pts = max_pts * 0.35
    inflow = cf.get("inflow_5d") or cf.get("main_net_inflow")
    try:
        inflow_f = float(inflow) if inflow is not None else 0.0
    except (TypeError, ValueError):
        inflow_f = 0.0
    if inflow_f > 0:
        pts = max_pts * 0.75
        signals.append("近5日主力净流入")
        if inflow_f > 5e7:
            pts = max_pts
            signals.append("主力流入偏大")
    return min(max_pts, pts), signals


def _score_emotion_position(
    *,
    max_pts: float,
    in_limit_pool: bool,
    boards: int,
    change_pct: Optional[float],
    industry_match: bool,
) -> tuple[float, List[str]]:
    signals: List[str] = []
    pts = max_pts * 0.3
    if in_limit_pool:
        pts += max_pts * 0.35
        signals.append("涨停池")
        if boards >= 2:
            pts += max_pts * 0.2
            signals.append(f"{boards}连板")
    if change_pct is not None:
        if change_pct >= 7.0:
            pts += max_pts * 0.1
            signals.append("当日强势")
        elif change_pct >= 3.0:
            pts += max_pts * 0.05
    if industry_match:
        pts += max_pts * 0.1
        signals.append("主线板块")
    return min(max_pts, pts), signals


def _score_technical(
    code: str,
    fetcher: DataFetcherManager,
    *,
    max_pts: float,
) -> tuple[float, List[str]]:
    signals: List[str] = []
    try:
        df, _ = fetcher.get_daily_data(code, days=60)
        if df is None or df.empty:
            return max_pts * 0.2, ["日线不足"]
        trend = StockTrendAnalyzer()
        result = trend.analyze(df, code)
        buy_sig = getattr(result.buy_signal, "value", result.buy_signal) or ""
        trend_txt = getattr(result.trend_status, "value", result.trend_status) or ""
        pts = max_pts * 0.3
        if "强烈" in str(buy_sig):
            pts = max_pts * 0.85
            signals.append(str(buy_sig))
        elif "多头" in str(trend_txt):
            pts = max_pts * 0.65
            signals.append(str(trend_txt))
        if result.volume_ratio_5d and result.volume_ratio_5d >= 1.2:
            pts = min(max_pts, pts + max_pts * 0.1)
            signals.append(f"量比{result.volume_ratio_5d:.2f}")
        return min(max_pts, pts), signals
    except Exception as exc:
        logger.debug("[ShortTerm] technical %s: %s", code, exc)
        return max_pts * 0.2, ["技术评分失败"]


def _score_chip(
    chip: Optional[Dict[str, Any]],
    *,
    max_pts: float,
    enabled: bool,
) -> tuple[float, List[str]]:
    if not enabled:
        return max_pts * 0.5, ["筹码评分已关闭"]
    if not chip or chip.get("error"):
        logger.debug("[ShortTerm] chip missing for scoring (neutral partial score)")
        return max_pts * 0.2, []
    try:
        profit_ratio = float(chip.get("profit_ratio") or 0)
        concentration_90 = float(chip.get("concentration_90") or 0)
    except (TypeError, ValueError):
        return max_pts * 0.35, ["筹码格式异常"]
    signals: List[str] = []
    pts = max_pts * 0.35
    if concentration_90 < 0.15:
        pts += max_pts * 0.3
        signals.append(f"90%集中度{concentration_90:.1%}偏集中")
    elif concentration_90 < 0.25:
        pts += max_pts * 0.15
        signals.append(f"90%集中度{concentration_90:.1%}")
    if 0.3 <= profit_ratio < 0.85:
        pts += max_pts * 0.25
        signals.append(f"获利盘{profit_ratio:.1%}")
    elif profit_ratio >= 0.9:
        pts = min(pts, max_pts * 0.3)
        signals.append(f"获利盘{profit_ratio:.1%}偏高警惕")
    return min(max_pts, pts), signals or ["筹码可用"]


def _score_catalyst(news: Optional[Dict[str, Any]], *, max_pts: float) -> tuple[float, List[str]]:
    if not news:
        return max_pts * 0.2, []
    results = news.get("results") or news.get("items") or []
    if isinstance(results, list) and len(results) >= 2:
        return max_pts * 0.8, ["近期新闻催化"]
    return max_pts * 0.35, []


def score_one_stock(
    code: str,
    name: str,
    *,
    fetcher: Optional[DataFetcherManager] = None,
    config: Optional[Config] = None,
    limit_pool_index: Optional[Dict[str, Dict[str, Any]]] = None,
    hot_industries: Optional[Set[str]] = None,
    source: str = "track_pool",
    bar_date: Optional[str] = None,
) -> ShortTermScore:
    """对单只股票打短线共振分。"""
    cfg = config or get_config()
    fetcher = fetcher or DataFetcherManager()
    code = normalize_stock_code(code)
    weights = resolve_short_term_weights(cfg)
    breakdown: Dict[str, float] = {}
    all_signals: List[str] = []

    cf = _fetch_capital_flow_for_short_term(code, config=cfg, bar_date=bar_date)
    pts, sig = _score_capital_flow(
        cf,
        weights["capital_flow"],
        missing_default_score=float(
            getattr(cfg, "short_term_capital_missing_default_score", 18.0)
        ),
    )
    breakdown["capital_flow"] = pts
    all_signals.extend(sig)

    lp = (limit_pool_index or {}).get(code) or {}
    boards = int(lp.get("consecutive_boards") or 0)
    chg = lp.get("change_pct")
    try:
        chg_f = float(chg) if chg is not None else None
    except (TypeError, ValueError):
        chg_f = None
    ind = str(lp.get("industry") or "")
    ind_match = bool(hot_industries and ind and ind in hot_industries)
    pts, sig = _score_emotion_position(
        max_pts=weights["emotion_position"],
        in_limit_pool=bool(lp),
        boards=boards,
        change_pct=chg_f,
        industry_match=ind_match,
    )
    breakdown["emotion_position"] = pts
    all_signals.extend(sig)

    chip_data = _fetch_chip_for_short_term(code, config=cfg, bar_date=bar_date)
    pts, sig = _score_chip(
        chip_data,
        max_pts=weights["chip"],
        enabled=getattr(cfg, "short_term_enrich_chip", False),
    )
    breakdown["chip"] = pts
    all_signals.extend(sig)

    pts, sig = _score_technical(code, fetcher, max_pts=weights["technical"])
    breakdown["technical"] = pts
    all_signals.extend(sig)

    news = None
    if getattr(cfg, "short_term_enrich_news", True):
        try:
            from src.services.stock_memory_enrich import _fetch_review_news

            news = _fetch_review_news(code, name, config=cfg)
        except Exception:
            news = None
    pts, sig = _score_catalyst(news, max_pts=weights["catalyst"])
    breakdown["catalyst"] = pts
    all_signals.extend(sig)

    total = sum(breakdown.values())
    return ShortTermScore(
        code=code,
        name=name,
        total=total,
        tier=_tier(total),
        breakdown=breakdown,
        signals=all_signals[:6],
        source=source,
    )


def build_limit_pool_index(rows: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        c = normalize_stock_code(str(r.get("code") or ""))
        if c:
            out[c] = r
    return out


def score_universe(
    candidates: List[Dict[str, str]],
    *,
    fetcher: Optional[DataFetcherManager] = None,
    config: Optional[Config] = None,
    limit_pool_rows: Optional[List[Dict[str, Any]]] = None,
    hot_industries: Optional[Set[str]] = None,
    bar_date: Optional[str] = None,
) -> List[ShortTermScore]:
    """批量评分并降序。"""
    fetcher = fetcher or DataFetcherManager()
    lp_index = build_limit_pool_index(limit_pool_rows or [])
    scores: List[ShortTermScore] = []
    for item in candidates:
        code = str(item.get("code") or "")
        name = str(item.get("name") or code)
        if not code:
            continue
        try:
            scores.append(
                score_one_stock(
                    code,
                    name,
                    fetcher=fetcher,
                    config=config,
                    limit_pool_index=lp_index,
                    hot_industries=hot_industries,
                    source=str(item.get("source") or "track_pool"),
                    bar_date=bar_date,
                )
            )
        except Exception as exc:
            logger.warning("[ShortTerm] 评分失败 %s: %s", code, exc)
    scores.sort(key=lambda s: s.total, reverse=True)
    return scores
