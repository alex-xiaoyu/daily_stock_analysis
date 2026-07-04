# -*- coding: utf-8 -*-
"""
adata 桥接层：可选依赖，fail-open，供 AdataFetcher / 每日选股 / 基本面补全复用。
"""

from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta
from typing import Any, Callable, List, Optional, Tuple

import pandas as pd

from data_provider.base import normalize_stock_code

logger = logging.getLogger(__name__)

_ADATA_MODULE: Any = None
_ADATA_IMPORT_TRIED = False
_ADATA_AVAILABLE = False


def is_adata_enabled() -> bool:
    return os.getenv("ADATA_ENABLED", "true").lower() != "false"


def is_adata_available() -> bool:
    """是否已安装且可导入 adata。"""
    global _ADATA_MODULE, _ADATA_IMPORT_TRIED, _ADATA_AVAILABLE
    if not is_adata_enabled():
        return False
    if _ADATA_IMPORT_TRIED:
        return _ADATA_AVAILABLE
    _ADATA_IMPORT_TRIED = True
    try:
        import adata as adata_mod

        _ADATA_MODULE = adata_mod
        _ADATA_AVAILABLE = True
    except Exception as exc:
        logger.debug("[adata] 未安装或导入失败: %s", exc)
        _ADATA_AVAILABLE = False
    return _ADATA_AVAILABLE


def get_adata_module() -> Any:
    if not is_adata_available():
        raise RuntimeError("adata 不可用（未安装或 ADATA_ENABLED=false）")
    return _ADATA_MODULE


def fetch_daily_market(
    stock_code: str,
    *,
    start_date: str,
    end_date: str,
    adjust_type: int = 1,
) -> Optional[pd.DataFrame]:
    """日 K（前复权默认）。"""
    if not is_adata_available():
        return None
    code = normalize_stock_code(stock_code)
    if not code or len(code) != 6:
        return None
    try:
        adata = get_adata_module()
        df = adata.stock.market.get_market(
            stock_code=code,
            k_type=1,
            start_date=start_date,
            end_date=end_date,
            adjust_type=adjust_type,
        )
        if df is None or df.empty:
            return None
        return df
    except Exception as exc:
        logger.debug("[adata] get_market %s 失败: %s", code, exc)
        return None


def fetch_capital_flow_daily(
    stock_code: str,
    *,
    days: int = 30,
) -> Optional[pd.DataFrame]:
    if not is_adata_available():
        return None
    code = normalize_stock_code(stock_code)
    end = datetime.now().strftime("%Y-%m-%d")
    start = (datetime.now() - timedelta(days=max(days, 5))).strftime("%Y-%m-%d")
    try:
        adata = get_adata_module()
        df = adata.stock.market.get_capital_flow(
            stock_code=code,
            start_date=start,
            end_date=end,
        )
        if df is None or df.empty:
            return None
        return df
    except Exception as exc:
        logger.debug("[adata] get_capital_flow %s 失败: %s", code, exc)
        return None


def parse_capital_flow_summary(df: pd.DataFrame) -> dict:
    """从 adata 日度资金流表提取主力净流入与滚动和。"""
    if df is None or df.empty:
        return {}
    work = df.copy()
    date_col = next((c for c in work.columns if "date" in str(c).lower()), work.columns[0])
    net_col = next(
        (c for c in work.columns if "main" in str(c).lower() and "net" in str(c).lower()),
        None,
    )
    if net_col is None:
        net_col = next((c for c in work.columns if "主力" in str(c) and "净" in str(c)), None)
    if net_col is None:
        return {}
    work = work.sort_values(date_col)
    latest = work.iloc[-1]
    series = pd.to_numeric(work[net_col], errors="coerce").fillna(0.0)
    return {
        "main_net_inflow": float(latest[net_col]) if pd.notna(latest[net_col]) else None,
        "inflow_5d": float(series.tail(5).sum()) if len(series) >= 1 else None,
        "inflow_10d": float(series.tail(10).sum()) if len(series) >= 1 else None,
        "source": "adata",
    }


def _codes_from_sina_spot() -> List[str]:
    import akshare as ak

    df = ak.stock_zh_a_spot()
    if df is None or df.empty:
        return []
    code_col = next(
        (c for c in df.columns if str(c) in ("代码", "code", "股票代码")),
        df.columns[0],
    )
    codes: List[str] = []
    for raw in df[code_col].astype(str).tolist():
        c = normalize_stock_code(raw)
        if c and len(c) == 6 and c not in codes:
            codes.append(c)
    return codes


def _codes_from_tushare_basic() -> List[str]:
    token = (os.getenv("TUSHARE_TOKEN") or "").strip()
    if not token:
        return []
    import tushare as ts

    pro = ts.pro_api(token)
    df = pro.stock_basic(exchange="", list_status="L", fields="ts_code")
    if df is None or df.empty:
        return []
    codes: List[str] = []
    for ts_code in df["ts_code"].astype(str).tolist():
        c = normalize_stock_code(ts_code.split(".")[0])
        if c and len(c) == 6 and c not in codes:
            codes.append(c)
    return codes


def _codes_from_adata_all_code() -> List[str]:
    if not is_adata_available():
        return []
    adata = get_adata_module()
    codes_df = adata.stock.info.all_code()
    if codes_df is None or codes_df.empty:
        return []
    code_col = next(
        (c for c in codes_df.columns if "code" in str(c).lower()),
        codes_df.columns[0],
    )
    codes: List[str] = []
    for raw in codes_df[code_col].astype(str).tolist():
        c = normalize_stock_code(raw)
        if c and len(c) == 6 and c not in codes:
            codes.append(c)
    return codes


def collect_a_share_code_list(
    *,
    max_codes: int = 6000,
) -> Tuple[List[str], str]:
    """
    收集 A 股 6 位代码列表。

    默认顺序：新浪现货 → Tushare → adata.all_code（all_code 走东财且慢，放最后）。
    """
    prefer_east = os.getenv("ADATA_CODE_LIST_PREFER_EASTMONEY", "false").lower() == "true"
    sources: List[Tuple[str, Callable[[], List[str]]]] = (
        [
            ("adata.all_code", _codes_from_adata_all_code),
            ("新浪代码表", _codes_from_sina_spot),
            ("tushare.stock_basic", _codes_from_tushare_basic),
        ]
        if prefer_east
        else [
            ("新浪代码表", _codes_from_sina_spot),
            ("tushare.stock_basic", _codes_from_tushare_basic),
            ("adata.all_code", _codes_from_adata_all_code),
        ]
    )
    for label, loader in sources:
        try:
            codes = loader()
            if codes:
                if max_codes > 0:
                    codes = codes[:max_codes]
                return codes, f"{label}({len(codes)}只)"
        except Exception as exc:
            logger.debug("[adata] %s 失败: %s", label, exc)
    return [], "无可用 A 股代码列表"


def normalize_adata_spot_to_picks(df: pd.DataFrame) -> pd.DataFrame:
    """
    将 adata list_market_current 转为每日选股可识别的列（_code/_name/_pct/_amount/_turnover）。
    """
    if df is None or df.empty:
        return pd.DataFrame()
    work = df.copy()
    code_col = next((c for c in work.columns if "code" in str(c).lower()), None)
    name_col = next((c for c in work.columns if "name" in str(c).lower()), None)
    pct_col = next((c for c in work.columns if "pct" in str(c).lower() or "涨跌幅" in str(c)), None)
    amt_col = next((c for c in work.columns if "amount" in str(c).lower() or "成交额" in str(c)), None)
    turn_col = next((c for c in work.columns if "turn" in str(c).lower() or "换手" in str(c)), None)
    if code_col is None:
        return pd.DataFrame()
    out = pd.DataFrame()
    out["_code"] = work[code_col].astype(str).str.replace(r"\D", "", regex=True).str[-6:]
    out["_name"] = work[name_col].astype(str) if name_col else out["_code"]
    out["_pct"] = pd.to_numeric(work[pct_col], errors="coerce") if pct_col else 0.0
    out["_amount"] = pd.to_numeric(work[amt_col], errors="coerce") if amt_col else 0.0
    out["_turnover"] = (
        pd.to_numeric(work[turn_col], errors="coerce") if turn_col else float("nan")
    )
    out = out[out["_code"].str.len() == 6]
    return out.dropna(subset=["_code"])


def fetch_a_share_spot_dataframe(
    *,
    batch_size: int = 400,
    max_codes: int = 6000,
) -> Tuple[Optional[pd.DataFrame], str]:
    """
    全市场现货：all_code + 分批 list_market_current。
    返回 (df, note)；失败返回 (None, error)。
    """
    if not is_adata_available():
        return None, "adata 不可用"
    try:
        adata = get_adata_module()
        codes, code_note = collect_a_share_code_list(max_codes=max_codes)
        if not codes:
            return None, code_note or "无有效 A 股代码"

        chunks: List[pd.DataFrame] = []
        for i in range(0, len(codes), batch_size):
            batch = codes[i : i + batch_size]
            part = adata.stock.market.list_market_current(code_list=batch)
            if part is not None and not part.empty:
                chunks.append(part)
        if not chunks:
            return None, "list_market_current 全部为空"
        raw = pd.concat(chunks, ignore_index=True)
        normalized = normalize_adata_spot_to_picks(raw)
        if normalized.empty:
            return None, "现货列映射失败"
        note = f"adata分批现货({len(normalized)}只,{code_note})"
        return normalized, note
    except Exception as exc:
        logger.warning("[adata] 全市场现货失败: %s", exc)
        return None, str(exc)
