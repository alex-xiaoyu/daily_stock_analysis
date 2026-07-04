# -*- coding: utf-8 -*-
"""
a-stock-data 风格 A 股数据客户端（基于 simonlin1212/a-stock-data SKILL.md V3.1 核心 HTTP 能力）。

优先直连东财/腾讯/同花顺/财联社；失败 fallback AKShare/Tushare/本地 short_term_market 缓存。
按交易日 JSON 缓存：data/a_stock_data/cache/{YYYY-MM-DD}/
"""

from __future__ import annotations

import json
import logging
import os
import re
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import requests

from data_provider import a_stock_endpoints as _ep

logger = logging.getLogger(__name__)

ENDPOINT_CATALOG = _ep.ENDPOINT_CATALOG

_CN_TZ = timezone(timedelta(hours=8))
_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

CORE_INDEX_CODES: Tuple[Tuple[str, str], ...] = (
    ("000001", "上证指数"),
    ("399001", "深证成指"),
    ("399006", "创业板指"),
    ("000688", "科创50"),
    ("899050", "北证50"),
)

_INDEX_SET = {c for c, _ in CORE_INDEX_CODES}


def is_a_stock_data_enabled() -> bool:
    return os.getenv("A_STOCK_DATA_ENABLED", "true").lower() != "false"


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _cache_dir(bar_date: str) -> Path:
    d = _repo_root() / "data" / "a_stock_data" / "cache" / bar_date.strip()[:10]
    d.mkdir(parents=True, exist_ok=True)
    return d


def _norm_code(code: str) -> str:
    s = re.sub(r"[^0-9]", "", str(code or ""))
    return s[-6:].zfill(6) if s else ""


def _norm_bar_date(bar_date: Optional[str]) -> str:
    if not bar_date:
        from src.core.trading_calendar import get_effective_trading_date

        return get_effective_trading_date("cn").strftime("%Y-%m-%d")
    s = str(bar_date).strip()[:10]
    if len(s) == 8 and s.isdigit():
        return f"{s[:4]}-{s[4:6]}-{s[6:8]}"
    return s


def _load_short_term_cache(bar_date: str) -> Optional[Dict[str, Any]]:
    path = _repo_root() / "data" / "short_term_market" / f"{bar_date}.json"
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


class AStockDataClient:
    """a-stock-data 能力封装：大盘事实、板块新闻驱动、资金流、热门板块、指数均线。"""

    def __init__(
        self,
        *,
        session: Optional[requests.Session] = None,
        cache_enabled: Optional[bool] = None,
        timeout: float = 15.0,
    ) -> None:
        self._session = session or requests.Session()
        self._session.headers.setdefault("User-Agent", _UA)
        self.timeout = timeout
        if cache_enabled is None:
            cache_enabled = os.getenv("A_STOCK_DATA_CACHE", "true").lower() != "false"
        self.cache_enabled = cache_enabled

    # ------------------------------------------------------------------ cache
    def _read_cache(self, bar_date: str, key: str) -> Optional[Any]:
        if not self.cache_enabled:
            return None
        path = _cache_dir(bar_date) / f"{key}.json"
        if not path.is_file():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None

    def _write_cache(self, bar_date: str, key: str, payload: Any) -> None:
        if not self.cache_enabled:
            return
        path = _cache_dir(bar_date) / f"{key}.json"
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    def _cached_call(
        self,
        bar_date: str,
        key: str,
        fn,
        *,
        force_refresh: bool = False,
    ) -> Any:
        bd = _norm_bar_date(bar_date)
        if not force_refresh:
            hit = self._read_cache(bd, key)
            if hit is not None:
                return hit
        data = fn()
        self._write_cache(bd, key, data)
        return data

    # ---------------------------------------------------------- low-level API（委托 a_stock_endpoints）
    def tencent_quote(self, codes: Sequence[str]) -> Dict[str, Dict[str, Any]]:
        try:
            out = _ep.tencent_quote(codes, session=self._session)
            for v in out.values():
                v["source"] = "a_stock_data.tencent"
            return out
        except Exception as exc:
            logger.warning("[AStockData] tencent_quote 失败: %s", exc)
            return {}

    def eastmoney_industry_rank(self, top_n: int = 20) -> Dict[str, Any]:
        out = _ep.industry_comparison(top_n=top_n, session=self._session)
        if out.get("status") != "ok":
            return {"status": "fetch_failed", "error": out.get("error"), "top": [], "bottom": []}
        out["source"] = "a_stock_data.eastmoney_industry"
        return out

    def eastmoney_sector_fund_flow_rank(self, *, n: int = 10) -> Dict[str, Any]:
        out = _ep.eastmoney_sector_fund_flow_rank(n=n, session=self._session)
        if out.get("status") == "ok":
            out["fetched_at"] = datetime.now(_CN_TZ).isoformat(timespec="seconds")
            out["source"] = "a_stock_data.eastmoney_sector_fund_flow"
        else:
            out = {"status": "fetch_failed", "error": out.get("error")}
        return out

    def hsgt_realtime(self) -> Dict[str, Any]:
        out = _ep.hsgt_realtime(session=self._session)
        if out.get("status") == "ok":
            return {
                "status": "ok",
                "points": out.get("points"),
                "hgt_close_yi": out.get("hgt_yi"),
                "sgt_close_yi": out.get("sgt_yi"),
                "total_yi": out.get("total_yi"),
                "source": "a_stock_data.ths_hsgt_realtime",
            }
        return {"status": "fetch_failed", "error": out.get("error")}

    def cls_telegraph(self, page_size: int = 50) -> List[Dict[str, Any]]:
        return _ep.cls_telegraph(page_size, session=self._session)

    def eastmoney_global_news(self, page_size: int = 50) -> List[Dict[str, Any]]:
        rows = _ep.eastmoney_global_news(page_size, session=self._session)
        for r in rows:
            r.setdefault("content", "")
        return rows

    def baidu_kline_with_ma(self, code: str, *, is_index: bool = False) -> Dict[str, Any]:
        out = _ep.baidu_kline_with_ma(code, is_index=is_index, session=self._session)
        if out.get("status") in ("ok", "empty"):
            out["source"] = "a_stock_data.baidu_kline"
            return out
        return {"status": "fetch_failed", "code": _norm_code(code), "error": out.get("error")}

    # ---------------------------------------------------------- fallback helpers
    def _fallback_northbound(self, bar_date: str) -> Dict[str, Any]:
        from src.services.market_capital_flow_fetch import fetch_northbound_for_date

        out = fetch_northbound_for_date(bar_date)
        out["fallback_from"] = "akshare"
        return out

    def _fallback_market_main_force(self, bar_date: str) -> Dict[str, Any]:
        from src.services.market_capital_flow_fetch import fetch_market_main_force_for_date

        out = fetch_market_main_force_for_date(bar_date)
        out["fallback_from"] = "akshare"
        return out

    def _fallback_sector_fund_flow(self, *, n: int = 10) -> Dict[str, Any]:
        from src.services.market_capital_flow_fetch import fetch_sector_fund_flow_rank_top

        return fetch_sector_fund_flow_rank_top(n=n)

    def _fallback_index_ma(self, code: str) -> Dict[str, Any]:
        from src.services.market_analysis_digest import compute_index_snapshot

        snap = compute_index_snapshot(code)
        if snap.get("status") != "ok":
            return snap
        return {
            "status": "ok",
            "code": code,
            "close": snap.get("last_close"),
            "ma5": snap.get("ma5"),
            "ma10": snap.get("ma10"),
            "ma20": snap.get("ma20"),
            "ma60": snap.get("ma60"),
            "source": "fallback.daily_picks_em",
        }

    def _fallback_indices(self) -> List[Dict[str, Any]]:
        try:
            from data_provider.base import DataFetcherManager

            raw = DataFetcherManager().get_main_indices(region="cn") or []
            by_code = {_norm_code(str(it.get("code", ""))): it for it in raw}
            out: List[Dict[str, Any]] = []
            for code, name in CORE_INDEX_CODES:
                it = by_code.get(code) or {}
                cur = float(it.get("current") or 0)
                if code == "000001" and 0 < cur < 500:
                    cur = 0.0
                elif code == "000688" and 0 < cur < 200:
                    cur = 0.0
                out.append(
                    {
                        "code": code,
                        "name": name,
                        "instrument_type": "index",
                        "current": cur if cur > 0 else None,
                        "change_pct": it.get("change_pct"),
                        "status": "ok" if cur > 0 else "missing",
                        "source": "fallback.data_fetcher_manager",
                    }
                )
            return out
        except Exception as exc:
            logger.warning("[AStockData] fallback indices 失败: %s", exc)
            return []

    @staticmethod
    def _sector_keywords(name: str) -> List[str]:
        n = (name or "").strip()
        if not n:
            return []
        kws = [n]
        short = re.sub(r"(业|概念|板块|指数)$", "", n)
        if len(short) >= 2 and short not in kws:
            kws.append(short)
        if len(n) >= 4:
            kws.append(n[:4])
        # 「电力、热力生产和供应业」→ 电力 / 热力
        for part in re.split(r"[、，,/及]", n):
            part = part.strip()
            if len(part) >= 2 and part not in kws:
                kws.append(part)
        return kws

    @staticmethod
    def _classify_driver(title: str) -> str:
        t = title or ""
        if any(x in t for x in ("政策", "国务院", "央行", "证监会", "监管", "印发", "规划")):
            return "政策"
        if any(x in t for x in ("业绩", "净利润", "营收", "增持", "回购", "分红")):
            return "行业动态"
        if any(x in t for x in ("涨停", "突破", "大涨", "暴跌", "跌停")):
            return "事件"
        return "新闻"

    def _match_news_to_sectors(
        self,
        sectors: Sequence[Dict[str, Any]],
        news_items: Sequence[Dict[str, Any]],
        *,
        max_per_sector: int = 5,
    ) -> List[Dict[str, Any]]:
        blocks: List[Dict[str, Any]] = []
        for sec in sectors:
            name = str(sec.get("name") or "")
            if not name:
                continue
            kws = self._sector_keywords(name)
            drivers: List[Dict[str, Any]] = []
            for item in news_items:
                text = f"{item.get('title','')} {item.get('content','')}"
                if not any(kw in text for kw in kws if len(kw) >= 2):
                    continue
                drivers.append(
                    {
                        "title": (item.get("title") or "")[:120],
                        "time": item.get("time"),
                        "source": item.get("source"),
                        "driver_type": self._classify_driver(str(item.get("title") or "")),
                    }
                )
                if len(drivers) >= max_per_sector:
                    break
            block: Dict[str, Any] = {
                "sector": name,
                "change_pct": sec.get("change_pct"),
                "drivers": drivers,
                "driver_count": len(drivers),
            }
            blocks.append(block)
        return blocks

    # ============================================================== public API
    def get_market_facts(
        self,
        bar_date: Optional[str] = None,
        *,
        local_cache: Optional[Dict[str, Any]] = None,
        force_refresh: bool = False,
    ) -> Dict[str, Any]:
        """大盘指数、成交额、涨跌家数、炸板率（结合本地 short_term_market 缓存）。"""
        bd = _norm_bar_date(bar_date)

        def _build() -> Dict[str, Any]:
            st_cache = local_cache or _load_short_term_cache(bd) or {}
            stats = dict(st_cache.get("market_stats") or {})
            limit_rows = list(st_cache.get("limit_up_pool") or [])

            from src.services.short_term_emotion import summarize_limit_up_pool

            limit_summary = summarize_limit_up_pool(limit_rows)

            quotes = self.tencent_quote([c for c, _ in CORE_INDEX_CODES])
            indices: List[Dict[str, Any]] = []
            for code, name in CORE_INDEX_CODES:
                q = quotes.get(code) or {}
                price = float(q.get("price") or 0)
                qname = str(q.get("name") or "")
                # 000001 若被误解析为平安银行（~10 元），丢弃
                if code == "000001" and price < 500:
                    q = {}
                elif code == "000688" and price < 200:
                    q = {}
                if q:
                    amt_yi = round(float(q.get("amount_wan") or 0) / 10000, 0)
                    indices.append(
                        {
                            "code": code,
                            "name": name,
                            "instrument_type": "index",
                            "current": q.get("price"),
                            "change_pct": q.get("change_pct"),
                            "amount_yi": amt_yi,
                            "volume_ratio": q.get("vol_ratio"),
                            "status": "ok" if float(q.get("price") or 0) > 100 else "suspect",
                            "source": q.get("source"),
                        }
                    )
                else:
                    indices.append(
                        {
                            "code": code,
                            "name": name,
                            "instrument_type": "index",
                            "status": "missing",
                        }
                    )

            if not any(i.get("status") == "ok" for i in indices):
                indices = self._fallback_indices()

            participants = int(stats.get("up_count", 0)) + int(stats.get("down_count", 0))
            return {
                "bar_date": bd,
                "source": "a_stock_data",
                "fetched_at": datetime.now(_CN_TZ).isoformat(timespec="seconds"),
                "indices": indices,
                "market_stats": {
                    **stats,
                    "up_ratio": round(int(stats.get("up_count", 0)) / participants, 4)
                    if participants
                    else None,
                },
                "total_amount_yi": stats.get("total_amount"),
                "limit_pool_summary": limit_summary,
                "broken_rate": limit_summary.get("broken_rate"),
            }

        return self._cached_call(bd, "market_facts", _build, force_refresh=force_refresh)

    def get_hot_sectors(
        self,
        bar_date: Optional[str] = None,
        *,
        top_n: int = 10,
        force_refresh: bool = False,
    ) -> Dict[str, Any]:
        """板块涨跌幅排名 + 主力净流入排名。"""
        bd = _norm_bar_date(bar_date)

        def _build() -> Dict[str, Any]:
            rank = self.eastmoney_industry_rank(top_n=top_n)
            fund = self.eastmoney_sector_fund_flow_rank(n=top_n)
            if rank.get("status") != "ok":
                st = _load_short_term_cache(bd) or {}
                sr = st.get("sector_rankings") or {}
                rank = {
                    "status": "fallback_cache",
                    "top": list(sr.get("top") or [])[:top_n],
                    "bottom": list(sr.get("bottom") or [])[:top_n],
                    "source": "short_term_market_cache",
                }
            if fund.get("status") != "ok":
                fund = self._fallback_sector_fund_flow(n=top_n)
                fund["fallback_from"] = "akshare"
            # 合并资金流进涨幅榜
            flow_map = {
                str(r.get("name")): r.get("main_net_yi")
                for r in (fund.get("inflow_top") or [])
            }
            top_enriched = []
            for row in rank.get("top") or []:
                item = dict(row)
                if item.get("name") in flow_map:
                    item["main_net_yi"] = flow_map[item["name"]]
                top_enriched.append(item)
            return {
                "bar_date": bd,
                "status": "ok",
                "top": top_enriched,
                "bottom": rank.get("bottom") or [],
                "fund_flow": fund,
                "source": "a_stock_data.get_hot_sectors",
            }

        return self._cached_call(bd, "hot_sectors", _build, force_refresh=force_refresh)

    def get_capital_flow(
        self,
        bar_date: Optional[str] = None,
        *,
        force_refresh: bool = False,
    ) -> Dict[str, Any]:
        """主力/北向/板块资金流。"""
        bd = _norm_bar_date(bar_date)

        def _build() -> Dict[str, Any]:
            north_rt = self.hsgt_realtime()
            sector_ff = self.eastmoney_sector_fund_flow_rank(n=8)

            north: Dict[str, Any]
            if north_rt.get("status") == "ok":
                north = {
                    "status": "ok",
                    "bar_date": bd,
                    "net_buy_amount_yi": north_rt.get("total_yi"),
                    "hgt_yi": north_rt.get("hgt_close_yi"),
                    "sgt_yi": north_rt.get("sgt_close_yi"),
                    "unit_note": "同花顺分钟累计收盘口径，亿元",
                    "source": north_rt.get("source"),
                }
            else:
                north = self._fallback_northbound(bd)

            main = self._fallback_market_main_force(bd)
            if main.get("status") != "ok":
                main = {"status": "missing", "bar_date": bd, "note": "大盘主力需 akshare 历史表"}

            if sector_ff.get("status") != "ok":
                sector_ff = self._fallback_sector_fund_flow(n=8)
                sector_ff["fallback_from"] = "akshare"

            return {
                "bar_date": bd,
                "northbound": north,
                "market_main_force": main,
                "sector_fund_flow_rank": sector_ff,
                "source": "a_stock_data.get_capital_flow",
            }

        return self._cached_call(bd, "capital_flow", _build, force_refresh=force_refresh)

    def get_sector_news_drivers(
        self,
        bar_date: Optional[str] = None,
        *,
        top_n: int = 5,
        sectors: Optional[Sequence[Dict[str, Any]]] = None,
        force_refresh: bool = False,
    ) -> Dict[str, Any]:
        """板块新闻驱动：优先同花顺本地库（7×24 轮询落盘），空板块再用东财快讯补全。"""
        bd = _norm_bar_date(bar_date)

        def _build() -> Dict[str, Any]:
            sector_rows: List[Dict[str, Any]] = list(sectors or [])
            if not sector_rows:
                st = _load_short_term_cache(bd) or {}
                sr = st.get("sector_rankings") or {}
                sector_rows = list(sr.get("top") or [])[:top_n] + list(sr.get("bottom") or [])[:top_n]
            if not sector_rows:
                hot = self.get_hot_sectors(bd, top_n=max(top_n, 5), force_refresh=True)
                sector_rows = list(hot.get("top") or [])[:top_n] + list(hot.get("bottom") or [])[:top_n]

            try:
                from src.services.ths_realtime_news_store import build_sector_news_drivers

                ths = build_sector_news_drivers(sector_rows, days=3, max_per_sector=5)
            except Exception as exc:
                logger.warning("[AStockData] sector_news THS 读取失败: %s", exc)
                ths = {"status": "empty", "sectors": [], "market_index_news": []}

            blocks = list(ths.get("sectors") or [])
            index_news = list(ths.get("market_index_news") or [])
            block_by_name = {str(b.get("sector") or ""): b for b in blocks}

            empty_rows = [
                row
                for row in sector_rows
                if (block_by_name.get(str(row.get("name") or "")) or {}).get("driver_count", 0) == 0
            ]
            if empty_rows:
                em_news = self.eastmoney_global_news(40)
                for eb in self._match_news_to_sectors(empty_rows, em_news, max_per_sector=5):
                    if eb.get("driver_count", 0) <= 0:
                        continue
                    name = str(eb.get("sector") or "")
                    if name in block_by_name:
                        block_by_name[name]["drivers"] = eb["drivers"]
                        block_by_name[name]["driver_count"] = eb["driver_count"]
                        block_by_name[name]["source_enriched"] = "eastmoney_global_news"
                    else:
                        blocks.append(eb)

            has_any = any(b.get("driver_count", 0) > 0 for b in blocks)
            source = str(ths.get("source") or "data/ths_realtime_news.json")
            if any(b.get("source_enriched") for b in blocks):
                source = f"{source}+eastmoney_global_news"

            return {
                "status": "ok" if has_any or index_news else "empty",
                "bar_date": bd,
                "lookback_days": ths.get("lookback_days") or 3,
                "source": source,
                "ths_updated_at": ths.get("updated_at"),
                "sectors": blocks,
                "market_index_news": index_news,
                "deprecated_sources": {"cls_telegraph": "404_offline"},
            }

        return self._cached_call(bd, "sector_news_drivers", _build, force_refresh=force_refresh)

    def get_index_ma(
        self,
        code: str,
        *,
        bar_date: Optional[str] = None,
        force_refresh: bool = False,
    ) -> Dict[str, Any]:
        """指数 MA5/10/20/60，优先百度 K 线，失败 fallback 东财日线。"""
        bd = _norm_bar_date(bar_date)
        c = _norm_code(code)
        is_index = c in _INDEX_SET

        def _build() -> Dict[str, Any]:
            snap = self.baidu_kline_with_ma(c, is_index=is_index)
            if snap.get("status") == "ok" and snap.get("ma20") is not None:
                return snap
            fb = self._fallback_index_ma(c)
            if snap.get("status") != "ok":
                fb["primary_error"] = snap.get("error")
            else:
                fb["note"] = "baidu 缺 MA，已用东财日线补全"
            return fb

        key = f"index_ma_{c}"
        return self._cached_call(bd, key, _build, force_refresh=force_refresh)

    def get_index_ma_batch(
        self,
        codes: Optional[Sequence[str]] = None,
        *,
        bar_date: Optional[str] = None,
    ) -> Dict[str, Any]:
        codes = codes or [c for c, _ in CORE_INDEX_CODES]
        out: Dict[str, Any] = {}
        for code in codes:
            out[_norm_code(code)] = self.get_index_ma(code, bar_date=bar_date)
        return out

    # ========================================================== 全量端点 API
    def list_endpoints(self) -> Dict[str, Dict[str, Any]]:
        return dict(ENDPOINT_CATALOG)

    def fetch_all_endpoints(
        self,
        *,
        sample_code: str = "600519",
        bar_date: Optional[str] = None,
        force_refresh: bool = False,
    ) -> Dict[str, Any]:
        """探测 SKILL.md 全部 28+ 端点，返回 ok/error/skipped 汇总。"""
        bd = _norm_bar_date(bar_date)

        def _build() -> Dict[str, Any]:
            return _ep.probe_all_endpoints(
                sample_code=sample_code,
                trade_date=bd,
                session=self._session,
            )

        return self._cached_call(bd, "probe_all_endpoints", _build, force_refresh=force_refresh)

    def get_mootdx_bars(self, code: str, **kwargs: Any) -> Dict[str, Any]:
        return _ep.mootdx_bars(code, **kwargs)

    def get_mootdx_quotes(self, codes: Sequence[str]) -> Dict[str, Any]:
        return _ep.mootdx_quotes(codes)

    def get_mootdx_transaction(self, code: str, trade_date: str) -> Dict[str, Any]:
        return _ep.mootdx_transaction(code, trade_date)

    def get_eastmoney_reports(self, code: str, **kwargs: Any) -> List[Dict[str, Any]]:
        return _ep.eastmoney_reports(code, session=self._session, **kwargs)

    def get_ths_eps_forecast(self, code: str) -> Dict[str, Any]:
        return _ep.ths_eps_forecast(code, session=self._session)

    def get_iwencai_search(self, query: str, **kwargs: Any) -> Dict[str, Any]:
        return _ep.iwencai_search(query, **kwargs)

    def get_ths_hot_reason(self, trade_date: Optional[str] = None) -> Dict[str, Any]:
        return _ep.ths_hot_reason(trade_date, session=self._session)

    def get_northbound_history(self, n: int = 20) -> Dict[str, Any]:
        return _ep.load_northbound_history(n)

    def get_baidu_concept_blocks(self, code: str) -> Dict[str, Any]:
        return _ep.baidu_concept_blocks(code, session=self._session)

    def get_fund_flow_minute(self, code: str) -> List[Dict[str, Any]]:
        return _ep.eastmoney_fund_flow_minute(code, session=self._session)

    def get_dragon_tiger_board(self, code: str, trade_date: str, **kwargs: Any) -> Dict[str, Any]:
        return _ep.dragon_tiger_board(code, trade_date, session=self._session, **kwargs)

    def get_daily_dragon_tiger(self, trade_date: Optional[str] = None) -> Dict[str, Any]:
        return _ep.daily_dragon_tiger(trade_date, session=self._session)

    def get_lockup_expiry(self, code: str, trade_date: str, **kwargs: Any) -> Dict[str, Any]:
        return _ep.lockup_expiry(code, trade_date, session=self._session, **kwargs)

    def get_margin_trading(self, code: str, **kwargs: Any) -> List[Dict[str, Any]]:
        return _ep.margin_trading(code, session=self._session, **kwargs)

    def get_block_trade(self, code: str, **kwargs: Any) -> List[Dict[str, Any]]:
        return _ep.block_trade(code, session=self._session, **kwargs)

    def get_holder_num_change(self, code: str, **kwargs: Any) -> List[Dict[str, Any]]:
        return _ep.holder_num_change(code, session=self._session, **kwargs)

    def get_dividend_history(self, code: str, **kwargs: Any) -> List[Dict[str, Any]]:
        return _ep.dividend_history(code, session=self._session, **kwargs)

    def get_stock_fund_flow_120d(self, code: str) -> List[Dict[str, Any]]:
        return _ep.stock_fund_flow_120d(code, session=self._session)

    def get_eastmoney_stock_news(self, code: str, **kwargs: Any) -> List[Dict[str, Any]]:
        return _ep.eastmoney_stock_news(code, session=self._session, **kwargs)

    def get_mootdx_finance(self, code: str) -> Dict[str, Any]:
        return _ep.mootdx_finance(code)

    def get_mootdx_f10(self, code: str, **kwargs: Any) -> Dict[str, Any]:
        return _ep.mootdx_f10(code, **kwargs)

    def get_eastmoney_stock_info(self, code: str) -> Dict[str, Any]:
        return _ep.eastmoney_stock_info(code, session=self._session)

    def get_sina_financial_report(self, code: str, report_type: str = "lrb") -> Dict[str, Any]:
        return _ep.sina_financial_report(code, report_type, session=self._session)

    def get_cninfo_announcements(self, code: str, **kwargs: Any) -> List[Dict[str, Any]]:
        return _ep.cninfo_announcements(code, session=self._session, **kwargs)


_default_client: Optional[AStockDataClient] = None


def get_a_stock_data_client() -> AStockDataClient:
    global _default_client
    if _default_client is None:
        _default_client = AStockDataClient()
    return _default_client
