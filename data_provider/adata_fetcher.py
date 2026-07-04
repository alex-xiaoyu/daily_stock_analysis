# -*- coding: utf-8 -*-
"""
AdataFetcher - A 股多源自动切换（Priority 默认 0，与 efinance 并列，靠 ADATA_PRIORITY 调节）

依赖：pip install adata
"""

from __future__ import annotations

import logging
import os
import re
from datetime import datetime
from typing import Optional

import pandas as pd

from data_provider.adata_bridge import fetch_daily_market, is_adata_available
from data_provider.base import (
    BaseFetcher,
    DataFetchError,
    STANDARD_COLUMNS,
    _is_hk_market,
    is_bse_code,
    normalize_stock_code,
)

logger = logging.getLogger(__name__)


def _is_us_code(stock_code: str) -> bool:
    code = stock_code.strip().upper()
    return bool(re.match(r"^[A-Z]{1,5}(\.[A-Z])?$", code))


class AdataFetcher(BaseFetcher):
    """adata 日 K 数据源；未安装时由 DataFetcherManager 跳过实例化。"""

    name = "AdataFetcher"
    priority = int(os.getenv("ADATA_PRIORITY", "0"))

    def __init__(self) -> None:
        if not is_adata_available():
            raise DataFetchError("adata 未安装，无法初始化 AdataFetcher")

    def _fetch_raw_data(self, stock_code: str, start_date: str, end_date: str) -> pd.DataFrame:
        if _is_us_code(stock_code) or _is_hk_market(stock_code) or is_bse_code(stock_code):
            raise DataFetchError(f"AdataFetcher 不支持该市场代码: {stock_code}")

        df = fetch_daily_market(
            stock_code,
            start_date=start_date,
            end_date=end_date,
            adjust_type=int(os.getenv("ADATA_ADJUST_TYPE", "1")),
        )
        if df is None or df.empty:
            raise DataFetchError(f"adata 未返回 {stock_code} 的 K 线数据")
        if len(df) < 5:
            raise DataFetchError(f"adata {stock_code} K 线行数过少: {len(df)}")
        return df

    def _normalize_data(self, df: pd.DataFrame, stock_code: str) -> pd.DataFrame:
        work = df.copy()
        col_map = {}
        for c in work.columns:
            lc = str(c).lower()
            if "date" in lc or "日期" in str(c):
                col_map[c] = "date"
            elif lc in ("open",) or "开盘" in str(c):
                col_map[c] = "open"
            elif lc in ("high",) or "最高" in str(c):
                col_map[c] = "high"
            elif lc in ("low",) or "最低" in str(c):
                col_map[c] = "low"
            elif lc in ("close",) or "收盘" in str(c):
                col_map[c] = "close"
            elif "volume" in lc or "成交量" in str(c):
                col_map[c] = "volume"
            elif "amount" in lc or "成交额" in str(c):
                col_map[c] = "amount"
            elif "pct" in lc or "涨跌幅" in str(c):
                col_map[c] = "pct_chg"
        work = work.rename(columns=col_map)
        if "date" not in work.columns:
            raise DataFetchError(f"adata 数据缺少日期列: {list(df.columns)}")
        work["date"] = pd.to_datetime(work["date"], errors="coerce")
        work = work.dropna(subset=["date"])
        for col in ("open", "high", "low", "close", "volume", "amount", "pct_chg"):
            if col in work.columns:
                work[col] = pd.to_numeric(work[col], errors="coerce")
        out = work[[c for c in STANDARD_COLUMNS if c in work.columns]].copy()
        out["date"] = out["date"].dt.strftime("%Y-%m-%d")
        out = out.sort_values("date").drop_duplicates(subset=["date"], keep="last")
        if out.empty:
            raise DataFetchError(f"adata 标准化后为空: {stock_code}")
        return out.reset_index(drop=True)
