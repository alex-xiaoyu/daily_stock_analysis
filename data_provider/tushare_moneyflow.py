# -*- coding: utf-8 -*-
"""Tushare moneyflow 兜底（东财 push2 资金流 API 不可用时）。"""

from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta
from typing import Any, Dict, Optional

import pandas as pd

from data_provider.base import normalize_stock_code

logger = logging.getLogger(__name__)


def _to_ts_code(stock_code: str) -> Optional[str]:
    code = normalize_stock_code(stock_code)
    if not code or len(code) != 6:
        return None
    if code.startswith("6"):
        return f"{code}.SH"
    if code.startswith(("4", "8")):
        return f"{code}.BJ"
    return f"{code}.SZ"


def fetch_moneyflow_summary(
    stock_code: str,
    *,
    days: int = 15,
) -> Dict[str, Any]:
    """
    从 Tushare moneyflow 汇总主力净流入与近似主力净比。

    金额字段单位为万元（Tushare 文档约定）。
    """
    token = (os.getenv("TUSHARE_TOKEN") or "").strip()
    if not token:
        return {"status": "not_supported", "error": "TUSHARE_TOKEN 未配置"}

    ts_code = _to_ts_code(stock_code)
    if not ts_code:
        return {"status": "not_supported", "error": f"非 A 股代码: {stock_code}"}

    try:
        import tushare as ts

        pro = ts.pro_api(token)
        end = datetime.now().strftime("%Y%m%d")
        start = (datetime.now() - timedelta(days=max(days, 20))).strftime("%Y%m%d")
        df = pro.moneyflow(ts_code=ts_code, start_date=start, end_date=end)
    except Exception as exc:
        logger.warning("[TushareMoneyflow] %s 失败: %s", stock_code, exc)
        return {"status": "not_supported", "error": str(exc)}

    if df is None or df.empty:
        return {"status": "not_supported", "error": "moneyflow 返回空"}

    work = df.sort_values("trade_date").copy()
    for col in (
        "net_mf_amount",
        "buy_lg_amount",
        "buy_elg_amount",
        "sell_lg_amount",
        "sell_elg_amount",
    ):
        if col in work.columns:
            work[col] = pd.to_numeric(work[col], errors="coerce")

    latest = work.iloc[-1]
    main_net = float(latest["net_mf_amount"]) if pd.notna(latest.get("net_mf_amount")) else None
    tail5 = work["net_mf_amount"].tail(5) if "net_mf_amount" in work.columns else pd.Series(dtype=float)
    inflow_5d = float(tail5.sum()) if len(tail5) >= 1 and tail5.notna().any() else None

    main_net_ratio: Optional[float] = None
    if main_net is not None:
        lg_buy = float(latest.get("buy_lg_amount") or 0)
        elg_buy = float(latest.get("buy_elg_amount") or 0)
        lg_sell = float(latest.get("sell_lg_amount") or 0)
        elg_sell = float(latest.get("sell_elg_amount") or 0)
        denom = lg_buy + elg_buy + lg_sell + elg_sell
        if denom > 0:
            main_net_ratio = round(main_net / denom * 100.0, 2)

    return {
        "status": "partial",
        "main_net_inflow": main_net,
        "main_net_ratio_pct": main_net_ratio,
        "inflow_5d": inflow_5d,
        "trade_date": str(latest.get("trade_date", "")),
        "source": "tushare_moneyflow",
        "unit": "万元",
    }
