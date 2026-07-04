# -*- coding: utf-8 -*-
"""全市场资金/北向/板块资金流抓取（写入 market_facts）。"""

from __future__ import annotations

import logging
from datetime import datetime
import os
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


def _norm_date(val: Any) -> Optional[str]:
    if val is None:
        return None
    if hasattr(val, "strftime"):
        return val.strftime("%Y-%m-%d")
    s = str(val).strip()[:10]
    if len(s) >= 10 and s[4] == "-":
        return s
    if len(s) == 8 and s.isdigit():
        return f"{s[:4]}-{s[4:6]}-{s[6:8]}"
    return None


def _row_for_date(df, date_col: str, bar_date: str):
    if df is None or df.empty:
        return None
    work = df.copy()
    work["_d"] = work[date_col].apply(_norm_date)
    hit = work[work["_d"] == bar_date]
    if hit.empty:
        hit = work[work["_d"] <= bar_date].sort_values("_d").tail(1)
    if hit.empty:
        return None
    return hit.iloc[-1]


def fetch_northbound_for_date(bar_date: str) -> Dict[str, Any]:
    """北向资金（沪深港通历史，东财）。"""
    try:
        import akshare as ak

        df = ak.stock_hsgt_hist_em(symbol="北向资金")
    except Exception as exc:
        logger.warning("[MarketFlow] 北向 hist 失败: %s", exc)
        return {"status": "fetch_failed", "error": str(exc)}

    if df is None or df.empty:
        return {"status": "empty"}

    row = _row_for_date(df, "日期", bar_date)
    if row is None:
        return {"status": "no_row_for_date", "bar_date": bar_date}

    net_buy = row.get("当日成交净买额")
    inflow = row.get("当日资金流入")
    try:
        net_buy_f = float(net_buy) if net_buy is not None else None
    except (TypeError, ValueError):
        net_buy_f = None
    try:
        inflow_f = float(inflow) if inflow is not None else None
    except (TypeError, ValueError):
        inflow_f = None

    return {
        "status": "ok",
        "bar_date": bar_date,
        "net_buy_amount_yi": round(net_buy_f / 1e8, 2) if net_buy_f is not None else None,
        "fund_inflow_yi": round(inflow_f / 1e8, 2) if inflow_f is not None else None,
        "unit_note": "东财接口金额单位为元，已换算为亿元",
        "source": "akshare.stock_hsgt_hist_em",
    }


def fetch_market_main_force_for_date(bar_date: str) -> Dict[str, Any]:
    """大盘主力/散户资金流（东财大盘资金流）。"""
    try:
        import akshare as ak

        df = ak.stock_market_fund_flow()
    except Exception as exc:
        logger.warning("[MarketFlow] 大盘资金流失败: %s", exc)
        return {"status": "fetch_failed", "error": str(exc)}

    if df is None or df.empty:
        return {"status": "empty"}

    row = _row_for_date(df, "日期", bar_date)
    if row is None:
        return {"status": "no_row_for_date", "bar_date": bar_date}

    def _f(key: str) -> Optional[float]:
        try:
            v = row.get(key)
            return float(v) if v is not None and str(v) != "nan" else None
        except (TypeError, ValueError):
            return None

    main_net = _f("主力净流入-净额")
    main_ratio = _f("主力净流入-净占比")
    small_net = _f("小单净流入-净额")
    small_ratio = _f("小单净流入-净占比")

    return {
        "status": "ok",
        "bar_date": bar_date,
        "main_force_net_yi": round(main_net / 1e8, 2) if main_net is not None else None,
        "main_force_net_ratio_pct": main_ratio,
        "retail_small_net_yi": round(small_net / 1e8, 2) if small_net is not None else None,
        "retail_small_net_ratio_pct": small_ratio,
        "sh_index_change_pct": _f("上证-涨跌幅"),
        "sz_index_change_pct": _f("深证-涨跌幅"),
        "unit_note": "净额为东财口径，单位元→亿元",
        "source": "akshare.stock_market_fund_flow",
    }


def fetch_sector_fund_flow_rank_top(*, n: int = 10) -> Dict[str, Any]:
    """行业板块主力净流入 Top/Bottom（今日）。"""
    try:
        import akshare as ak

        df = ak.stock_sector_fund_flow_rank(indicator="今日", sector_type="行业资金流")
    except Exception as exc:
        logger.warning("[MarketFlow] 板块资金流排名失败: %s", exc)
        return {"status": "fetch_failed", "error": str(exc)}

    if df is None or df.empty:
        return {"status": "empty"}

    name_col = "名称" if "名称" in df.columns else df.columns[0]
    amt_col = "今日主力净流入-净额" if "今日主力净流入-净额" in df.columns else None
    pct_col = "今日主力净流入-净占比" if "今日主力净流入-净占比" in df.columns else None
    chg_col = "今日涨跌幅" if "今日涨跌幅" in df.columns else None

    rows: List[Dict[str, Any]] = []
    for _, r in df.iterrows():
        item: Dict[str, Any] = {"name": str(r.get(name_col, ""))}
        if chg_col:
            try:
                item["change_pct"] = float(r.get(chg_col))
            except (TypeError, ValueError):
                pass
        if amt_col:
            try:
                item["main_net_yi"] = round(float(r.get(amt_col)) / 1e8, 2)
            except (TypeError, ValueError):
                pass
        if pct_col:
            try:
                item["main_net_ratio_pct"] = float(r.get(pct_col))
            except (TypeError, ValueError):
                pass
        rows.append(item)

    if amt_col:
        rows.sort(key=lambda x: x.get("main_net_yi") or 0.0, reverse=True)
    top = rows[:n]
    bottom = list(reversed(rows[-n:])) if len(rows) >= n else rows[:0]
    return {
        "status": "ok",
        "fetched_at": datetime.now().isoformat(timespec="seconds"),
        "inflow_top": top,
        "inflow_bottom": bottom,
        "source": "akshare.stock_sector_fund_flow_rank",
    }


def build_capital_flows_package(bar_date: str) -> Dict[str, Any]:
    """汇总全市场资金相关字段（优先 a-stock-data）。"""
    if os.getenv("A_STOCK_DATA_ENABLED", "true").lower() != "false":
        try:
            from data_provider.data_fetcher import get_a_stock_data_client

            pkg = get_a_stock_data_client().get_capital_flow(bar_date)
            if pkg.get("northbound") or pkg.get("sector_fund_flow_rank"):
                return pkg
        except Exception as exc:
            logger.warning("[MarketFlow] a-stock-data 资金流失败，fallback: %s", exc)

    north = fetch_northbound_for_date(bar_date)
    main = fetch_market_main_force_for_date(bar_date)
    sector = fetch_sector_fund_flow_rank_top(n=8)
    return {
        "bar_date": bar_date,
        "northbound": north,
        "market_main_force": main,
        "sector_fund_flow_rank": sector,
    }
