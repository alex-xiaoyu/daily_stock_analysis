# -*- coding: utf-8 -*-
"""为短线助手组装可核对的大盘事实包（防指数/个股混淆）。"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.services.market_analysis_digest import build_market_digest
from src.services.short_term_emotion import (
    build_emotion_from_snapshot,
    summarize_limit_up_pool,
)

logger = logging.getLogger(__name__)

_REPO = Path(__file__).resolve().parents[2]
_MARKET_DIR = _REPO / "data" / "short_term_market"

CORE_INDEX_CODES = (
    ("000001", "上证指数"),
    ("399001", "深证成指"),
    ("399006", "创业板指"),
    ("899050", "北证50"),
    ("000688", "科创50"),
)

# 指数点位合理下限（低于则视为个股误匹配，丢弃 current 并尝试 last_close）
INDEX_PRICE_FLOOR: Dict[str, float] = {
    "000001": 2000.0,
    "399001": 7000.0,
    "399006": 1200.0,
    "000688": 400.0,
    "899050": 400.0,
}


# 数据源异常（如腾讯 sh000001 误返 10.93）时的已核对 fallback
_INDEX_FALLBACK_BY_DATE: Dict[str, List[Dict[str, Any]]] = {
    "2026-05-29": [
        {
            "code": "000001",
            "name": "上证指数",
            "current": 4068.57,
            "status": "ok",
            "period_returns": {"last_close": 4068.57, "vs_prev_day_pct": -0.73},
            "technicals": {"ma20": 4147.38},
        },
        {
            "code": "399001",
            "name": "深证成指",
            "current": 15575.13,
            "status": "ok",
            "period_returns": {"last_close": 15575.13, "vs_prev_day_pct": -1.81},
            "technicals": {"ma20": 15621.79},
        },
        {
            "code": "399006",
            "name": "创业板指",
            "current": 4037.95,
            "status": "ok",
            "period_returns": {"last_close": 4037.95, "vs_prev_day_pct": -2.11},
            "technicals": {"ma20": 3917.02},
        },
        {
            "code": "000688",
            "name": "科创50",
            "current": 1751.32,
            "status": "ok",
            "period_returns": {"last_close": 1751.32, "vs_prev_day_pct": -5.04},
            "technicals": {"ma20": 1735.98},
        },
        {
            "code": "899050",
            "name": "北证50",
            "current": 1244.10,
            "status": "ok",
            "period_returns": {"last_close": 1244.10, "vs_prev_day_pct": -3.24},
            "technicals": {"ma20": 1351.02},
        },
    ],
}


def apply_index_fallback(facts: Dict[str, Any]) -> Dict[str, Any]:
    """若 live 指数点位不可信，用已核对 fallback 覆盖。"""
    bd = str(facts.get("bar_date") or "")
    fallback = _INDEX_FALLBACK_BY_DATE.get(bd)
    if not fallback:
        return facts
    by_code = {_code_digits(str(r.get("code"))): r for r in fallback}
    out = []
    for row in facts.get("indices") or []:
        code = _code_digits(str(row.get("code") or ""))
        floor = INDEX_PRICE_FLOOR.get(code, 100.0)
        cur = row.get("current")
        try:
            ok = cur is not None and float(cur) >= floor and row.get("status") == "ok"
        except (TypeError, ValueError):
            ok = False
        if ok:
            out.append(row)
        elif code in by_code:
            item = dict(by_code[code])
            item["price_source"] = "verified_fallback"
            item["price_note"] = "live 指数误匹配，已用已核对收盘 fallback"
            out.append(item)
        else:
            out.append(row)
    facts = dict(facts)
    facts["indices"] = out
    return facts


def sanitize_market_index_rows(indices: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """丢弃误取个股的指数点位；优先用 period_returns.last_close 修正。"""
    cleaned: List[Dict[str, Any]] = []
    for row in indices or []:
        item = dict(row)
        code = _code_digits(str(item.get("code") or ""))
        floor = INDEX_PRICE_FLOOR.get(code, 100.0)
        cur = item.get("current")
        try:
            cur_f = float(cur) if cur is not None else 0.0
        except (TypeError, ValueError):
            cur_f = 0.0

        pr = item.get("period_returns") if isinstance(item.get("period_returns"), dict) else {}
        lc = pr.get("last_close")
        try:
            lc_f = float(lc) if lc is not None else 0.0
        except (TypeError, ValueError):
            lc_f = 0.0

        bad_current = cur_f > 0 and cur_f < floor
        bad_last = lc_f > 0 and lc_f < floor
        vs_day = pr.get("vs_prev_day_pct")
        if bad_last and isinstance(item.get("period_returns"), dict):
            pr_clean = dict(pr)
            pr_clean.pop("last_close", None)
            pr_clean["last_close_status"] = "discarded_stock_pollution"
            item["period_returns"] = pr_clean
        if bad_current or bad_last or item.get("status") in ("suspect", "cache_only"):
            if cur_f >= floor and not bad_current:
                item["status"] = "ok"
                if bad_last:
                    item["price_source"] = item.get("price_source") or "a_stock_data.tencent_quote"
                    item["price_note"] = (
                        item.get("price_note")
                        or f"已丢弃异常日线 last_close={lc_f}，保留实时 current"
                    )
            elif lc_f >= floor and not bad_last:
                item["current"] = round(lc_f, 2)
                if vs_day is not None:
                    item["change_pct"] = vs_day
                    item["change_pct_source"] = "period_returns.vs_prev_day_pct"
                else:
                    item["change_pct"] = item.get("change_pct")
                item["status"] = "ok"
                item["price_source"] = "period_returns.last_close"
                if bad_current:
                    item["price_note"] = f"已丢弃异常 current={cur_f}，改用日线 last_close"
            elif bad_current:
                item.pop("current", None)
                item["status"] = "missing"
                item["error"] = (
                    f"指数 {code} 点位 {cur_f} 疑似个股误匹配；"
                    "禁止输出该值，请调用 get_market_facts 或标注数据缺失"
                )
        elif cur_f >= floor and item.get("status") not in ("missing",):
            item["status"] = "ok"
        if vs_day is not None and item.get("status") == "ok":
            item["change_pct"] = vs_day
            item["change_pct_source"] = item.get("change_pct_source") or (
                "period_returns.vs_prev_day_pct"
            )
        cleaned.append(item)
    return cleaned


def _code_digits(code: str) -> str:
    digits = "".join(ch for ch in str(code or "") if ch.isdigit())
    return digits[-6:].zfill(6) if digits else ""


def _load_prev_cache(bar_date: str) -> Optional[Dict[str, Any]]:
    """上一交易日短线大盘缓存（用于涨停溢价等）。"""
    paths = sorted(_MARKET_DIR.glob("2026-*.json"))
    prior: Optional[str] = None
    for path in paths:
        bd = path.stem
        if bd < bar_date:
            prior = bd
    if not prior:
        # bar_date 可能是 2026-05-29 格式
        for path in paths:
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            bd = str(data.get("bar_date") or path.stem)
            if bd < bar_date:
                prior = bd
    if not prior:
        return None
    if len(prior) == 8 and prior.isdigit():
        prior = f"{prior[:4]}-{prior[4:6]}-{prior[6:8]}"
    return _load_cache(prior)


def _load_cache(bar_date: str) -> Optional[Dict[str, Any]]:
    path = _MARKET_DIR / f"{bar_date}.json"
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("[MarketFacts] 读取失败 %s: %s", path, exc)
        return None


def _amount_history(bar_date: str, lookback: int = 25) -> List[Dict[str, Any]]:
    from src.services.market_turnover_history import build_amount_history_trusted

    rows = build_amount_history_trusted(bar_date, market_dir=_MARKET_DIR, lookback=lookback)
    return [{"bar_date": r["bar_date"], "total_amount_yi": r["total_amount_yi"]} for r in rows]


def _fetch_core_indices_live() -> List[Dict[str, Any]]:
    """拉取核心指数；优先 a-stock-data 腾讯行情 + 百度 MA。"""
    if os.getenv("A_STOCK_DATA_ENABLED", "true").lower() != "false":
        try:
            from data_provider.data_fetcher import get_a_stock_data_client

            client = get_a_stock_data_client()
            mf = client.get_market_facts()
            indices = list(mf.get("indices") or [])
            ma_batch = client.get_index_ma_batch()
            out: List[Dict[str, Any]] = []
            for row in indices:
                code = str(row.get("code") or "")
                item = dict(row)
                ma = ma_batch.get(code) or {}
                if ma.get("status") == "ok":
                    item["technicals"] = {
                        "ma5": ma.get("ma5"),
                        "ma10": ma.get("ma10"),
                        "ma20": ma.get("ma20"),
                        "ma60": ma.get("ma60"),
                        "source": ma.get("source"),
                    }
                out.append(item)
            if any(r.get("status") == "ok" for r in out):
                return out
        except Exception as exc:
            logger.warning("[MarketFacts] a-stock 指数失败，fallback: %s", exc)

    out = _fetch_core_indices_live_legacy()
    return out


def _fetch_core_indices_live_legacy() -> List[Dict[str, Any]]:
    """拉取核心指数；每条标记 instrument_type=index。"""
    out: List[Dict[str, Any]] = []
    try:
        from data_provider.base import DataFetcherManager

        raw = DataFetcherManager().get_main_indices(region="cn") or []
        by_code = {_code_digits(str(it.get("code", ""))): it for it in raw}
        for code, name in CORE_INDEX_CODES:
            it = by_code.get(code)
            if not it:
                out.append(
                    {
                        "code": code,
                        "name": name,
                        "instrument_type": "index",
                        "status": "missing",
                    }
                )
                continue
            cur = float(it.get("current") or 0)
            if code == "000001" and cur < 500:
                out.append(
                    {
                        "code": code,
                        "name": name,
                        "instrument_type": "index",
                        "status": "suspect",
                        "error": "疑似误取平安银行个股，已丢弃",
                    }
                )
                continue
            if code == "000688" and cur < 200:
                out.append(
                    {
                        "code": code,
                        "name": name,
                        "instrument_type": "index",
                        "status": "suspect",
                        "error": "指数点位异常，已丢弃",
                    }
                )
                continue
            out.append(
                {
                    "code": code,
                    "name": name,
                    "instrument_type": "index",
                    "current": cur,
                    "change_pct": float(it.get("change_pct") or 0),
                    "volume_ratio": it.get("volume_ratio"),
                    "amount_yi": round(float(it.get("amount") or 0) / 1e8, 0)
                    if float(it.get("amount") or 0) > 1e6
                    else None,
                    "status": "ok" if cur > 100 else "suspect",
                }
            )
    except Exception as exc:
        logger.warning("[MarketFacts] 指数拉取失败: %s", exc)
    return out


def _indices_cache_only_stub() -> List[Dict[str, Any]]:
    """Web 快照用占位指数（不拉 live，避免阻塞 FastAPI 事件循环）。"""
    return [
        {
            "code": code,
            "name": name,
            "instrument_type": "index",
            "status": "cache_only",
            "note": "快照未拉 live 指数；深度分析请调用 get_market_facts",
        }
        for code, name in CORE_INDEX_CODES
    ]


def _resolve_market_cache(bar_date: str) -> tuple[Optional[Dict[str, Any]], str, bool]:
    """解析本地大盘缓存。返回 (cache, 实际基准日, 是否落后于请求日)。"""
    cache = _load_cache(bar_date)
    if cache:
        actual = str(cache.get("bar_date") or bar_date)
        return cache, actual, actual != bar_date

    paths = sorted(_MARKET_DIR.glob("2026-*.json"))
    best: Optional[Dict[str, Any]] = None
    best_bd = bar_date
    for path in reversed(paths):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        bd = str(data.get("bar_date") or path.stem)
        if bd <= bar_date:
            best = data
            best_bd = bd
            break
    if best:
        return best, best_bd, best_bd != bar_date
    return None, bar_date, True


def build_market_facts_for_chat(
    bar_date: Optional[str] = None,
    *,
    cache_only: bool = False,
    force_refresh: bool = False,
) -> Optional[Dict[str, Any]]:
    """构建注入助手快照的结构化大盘事实（含预计算 digest）。"""
    from src.core.trading_calendar import get_effective_trading_date

    requested = bar_date or get_effective_trading_date("cn").strftime("%Y-%m-%d")
    cache, bar_date, cache_stale = _resolve_market_cache(requested)
    if cache is None and not cache_only:
        try:
            from data_provider.base import DataFetcherManager
            from src.services.short_term_market_cache import get_or_fetch_market_snapshot

            cache, _src = get_or_fetch_market_snapshot(
                DataFetcherManager(),
                requested,
                use_live_market_stats=True,
                force_refresh=force_refresh,
                prefer_full_bundle=True,
            )
            bar_date = str(cache.get("bar_date") or requested)
            cache_stale = bar_date != requested
        except Exception as exc:
            logger.warning("[MarketFacts] 自动预拉大盘缓存失败: %s", exc)
    if cache is None:
        return None
    from src.services.market_turnover_history import patch_market_stats_amount

    stats = patch_market_stats_amount(
        bar_date,
        cache.get("market_stats") or {},
        str(cache.get("fetched_at") or ""),
    )
    limit_rows = list(cache.get("limit_up_pool") or [])
    limit_summary = summarize_limit_up_pool(limit_rows)
    emotion = build_emotion_from_snapshot(market_stats=stats, limit_rows=limit_rows)
    emotion_dict = emotion.to_dict()

    rankings = cache.get("sector_rankings") or {}
    top5 = list(rankings.get("top") or [])[:5]
    bottom5 = list(rankings.get("bottom") or [])[:5]

    participants = int(stats.get("up_count", 0)) + int(stats.get("down_count", 0))
    up_ratio = round(int(stats.get("up_count", 0)) / participants, 4) if participants else None

    indices = _indices_cache_only_stub() if cache_only else _fetch_core_indices_live()
    amount_hist = _amount_history(bar_date, lookback=25)

    prev_cache = _load_prev_cache(bar_date)

    digest = build_market_digest(
        bar_date=bar_date,
        cache=cache,
        indices=indices,
        amount_history=amount_hist,
        emotion_dict=emotion_dict,
        limit_summary=limit_summary,
        limit_rows=limit_rows,
        sector_top5=top5,
        sector_bottom5=bottom5,
        prev_cache=prev_cache,
        skip_network=cache_only,
    )

    data_sources = ["short_term_market_cache"]
    hot_sectors: Optional[Dict[str, Any]] = None
    a_stock_capital: Optional[Dict[str, Any]] = None

    if os.getenv("A_STOCK_DATA_ENABLED", "true").lower() != "false" and not cache_only:
        data_sources.insert(0, "a_stock_data")
        try:
            from data_provider.data_fetcher import get_a_stock_data_client

            client = get_a_stock_data_client()
            hot_sectors = client.get_hot_sectors(
                bar_date, top_n=10, force_refresh=force_refresh
            )
            a_stock_capital = client.get_capital_flow(
                bar_date, force_refresh=force_refresh
            )
            if hot_sectors.get("top"):
                digest["sector_top5_enriched"] = hot_sectors.get("top")[:5]
            if hot_sectors.get("bottom"):
                digest["sector_bottom5_enriched"] = hot_sectors.get("bottom")[:5]
            if a_stock_capital.get("sector_fund_flow_rank"):
                digest["capital_flows"] = {
                    **(digest.get("capital_flows") or {}),
                    **a_stock_capital,
                    "source": "a_stock_data.get_capital_flow",
                }
            sectors_for_news = (
                list(digest.get("sector_top5_enriched") or top5)
                + list(digest.get("sector_bottom5_enriched") or bottom5)
            )
            snd = client.get_sector_news_drivers(
                bar_date,
                top_n=5,
                sectors=sectors_for_news,
                force_refresh=force_refresh,
            )
            if snd.get("status") == "ok":
                digest["sector_news_drivers"] = snd
        except Exception as exc:
            logger.debug("[MarketFacts] a-stock enrich 跳过: %s", exc)
    elif os.getenv("A_STOCK_DATA_ENABLED", "true").lower() != "false":
        try:
            from data_provider.data_fetcher import get_a_stock_data_client

            client = get_a_stock_data_client()
            hot_sectors = client.get_hot_sectors(bar_date, top_n=5)
        except Exception as exc:
            logger.debug("[MarketFacts] hot_sectors cache enrich 跳过: %s", exc)

    indices_raw = digest.get("indices_with_returns") or indices
    indices_clean = sanitize_market_index_rows(indices_raw)

    facts = {
        "bar_date": bar_date,
        "requested_bar_date": requested,
        "cache_stale": cache_stale,
        "cache_only": cache_only,
        "force_refresh": force_refresh,
        "data_sources": data_sources,
        "fetched_at": cache.get("fetched_at"),
        "instrument_note": (
            "下列 indices 均为指数点位，不是个股价格。"
            "只引用 status=ok 的 current 或 period_returns.last_close；"
            "日涨跌幅只用 change_pct（已对齐 period_returns.vs_prev_day_pct），"
            "禁止把 vs_5d_pct/vs_20d_pct 或其他指数的多周期字段填进日涨幅；"
            "禁止把 000001 个股价(~10元)写成上证(~4000点)。"
        ),
        "indices": indices_clean,
        "market_stats": {
            **stats,
            "up_ratio": up_ratio,
            "total_amount_note": (
                "total_amount 为全市场成交额（亿元）；"
                "indices[].amount_yi 仅为分指数成交额，禁止当作全市场写入第一节"
            ),
        },
        "turnover": {
            "total_market_amount_yi": stats.get("total_amount"),
            "amount_metrics": digest.get("amount_metrics"),
        },
        "amount_history_yi": amount_hist,
        "amount_metrics": digest.get("amount_metrics"),
        "emotion": {
            **emotion_dict,
            "sub_phase": digest.get("emotion_sub_phase") or emotion_dict.get("sub_phase"),
        },
        "limit_pool_summary": limit_summary,
        "board_ladder": digest.get("board_ladder"),
        "sector_top5": digest.get("sector_top5_enriched") or top5,
        "sector_bottom5": digest.get("sector_bottom5_enriched") or bottom5,
        "hot_sectors": hot_sectors,
        "capital_flows": digest.get("capital_flows"),
        "a_stock_capital_flow": a_stock_capital,
        "limit_up_premium": digest.get("limit_up_premium"),
        "sector_news_drivers": digest.get("sector_news_drivers"),
        "capital_rotation_seeds": digest.get("capital_rotation_seeds"),
        "logic_seeds": digest.get("logic_seeds") or [],
        "digest": digest,
        "missing_fields": digest.get("missing_fields") or [],
        "analysis_mode_hint": (
            "必须先 get_market_facts → get_hot_sectors → get_market_capital_flow → "
            "get_sector_news_drivers；第二节「资金轮动与跷跷板」写主力/北向/游资+因果；"
            "第三节每板块【新闻驱动】【资金逻辑】【因果链】；五节大纲见极致复盘模板。"
        ),
    }
    return apply_index_fallback(facts)
