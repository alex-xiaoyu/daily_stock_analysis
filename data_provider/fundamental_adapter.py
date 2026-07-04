# -*- coding: utf-8 -*-
"""
AkShare fundamental adapter (fail-open).

This adapter intentionally uses capability probing against multiple AkShare
endpoint candidates. It should never raise to caller; partial data is allowed.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

logger = logging.getLogger(__name__)

_DIVIDEND_KEYWORD_MAP: Dict[str, List[str]] = {
    "per_share": [
        "每股派息",
        "每股现金红利",
        "每股分红",
        "每股派现",
        "派现(元/股)",
        "派息(元/股)",
        "税前派息(元/股)",
        "现金分红(税前)",
    ],
    "plan_text": [
        "分配方案",
        "分红方案",
        "实施方案",
        "派息方案",
        "方案",
        "预案",
        "方案说明",
    ],
    "ex_dividend_date": ["除权除息日", "除息日", "除权日", "除权除息", "除息日期"],
    "record_date": ["股权登记日", "登记日"],
    "announce_date": ["公告日期", "公告日", "实施公告日", "预案公告日"],
    "report_date": ["报告期", "报告日期", "截止日期", "统计截止日期"],
}


def _safe_float(value: Any) -> Optional[float]:
    """Best-effort float conversion."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        try:
            return float(value)
        except (TypeError, ValueError):
            return None
    s = str(value).strip().replace(",", "").replace("%", "")
    if not s:
        return None
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


def _safe_str(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _safe_datetime(value: Any) -> Optional[datetime]:
    if value is None:
        return None
    try:
        parsed = pd.to_datetime(value)
    except Exception:
        return None
    if pd.isna(parsed):
        return None
    try:
        return parsed.to_pydatetime()
    except Exception:
        return None


def _normalize_code(raw: Any) -> str:
    s = _safe_str(raw).upper()
    if "." in s:
        s = s.split(".", 1)[0]
    s = re.sub(r"^(SH|SZ|BJ)", "", s)
    return s


def _ashare_em_market_tag(stock_code: str) -> str:
    """East Money fund-flow API market tag (sh/sz/bj)."""
    code = _normalize_code(stock_code)
    if code.startswith("6"):
        return "sh"
    if code.startswith(("4", "8", "9")):
        return "bj"
    return "sz"


def _parse_individual_fund_flow_df(stock_df: pd.DataFrame) -> Dict[str, Optional[float]]:
    """
    Parse AkShare ``stock_individual_fund_flow`` time-series (newest row + rolling sums).
    """
    if stock_df is None or stock_df.empty:
        return {}

    flow_col = next(
        (
            c
            for c in stock_df.columns
            if "主力净流入" in str(c) and "净额" in str(c)
        ),
        None,
    )
    if flow_col is None:
        flow_col = next(
            (c for c in stock_df.columns if any(k in str(c) for k in ("主力净流入", "净流入", "净额"))),
            None,
        )
    if flow_col is None:
        return {}

    work_df = stock_df.copy()
    work_df[flow_col] = pd.to_numeric(work_df[flow_col], errors="coerce")
    work_df = work_df.dropna(subset=[flow_col])
    if work_df.empty:
        return {}

    latest = work_df.iloc[-1]
    main_net = _safe_float(latest.get(flow_col))
    tail3 = work_df[flow_col].tail(3)
    tail5 = work_df[flow_col].tail(5)
    tail10 = work_df[flow_col].tail(10)
    return {
        "main_net_inflow": main_net,
        "inflow_3d": float(tail3.sum()) if len(tail3) >= 3 else (_safe_float(tail3.sum()) if len(tail3) > 1 else None),
        "inflow_5d": float(tail5.sum()) if len(tail5) >= 5 else (_safe_float(tail5.sum()) if len(tail5) > 1 else None),
        "inflow_10d": float(tail10.sum()) if len(tail10) >= 10 else (_safe_float(tail10.sum()) if len(tail10) > 1 else None),
    }


def _pick_by_keywords(row: pd.Series, keywords: List[str]) -> Optional[Any]:
    """
    Return first non-empty row value whose column name contains any keyword.
    """
    for col in row.index:
        col_s = str(col)
        if any(k in col_s for k in keywords):
            val = row.get(col)
            if val is not None and str(val).strip() not in ("", "-", "nan", "None"):
                return val
    return None


def _parse_dividend_plan_to_per_share(plan_text: str) -> Optional[float]:
    """Parse per-share cash dividend from Chinese plan text."""
    text = _safe_str(plan_text)
    if not text:
        return None

    for pattern in (
        r"(?:每)?\s*10\s*股?\s*派(?:发)?\s*([0-9]+(?:\.[0-9]+)?)\s*元",
        r"10\s*派\s*([0-9]+(?:\.[0-9]+)?)\s*元",
    ):
        match = re.search(pattern, text)
        if match:
            parsed = _safe_float(match.group(1))
            if parsed is not None and parsed > 0:
                return parsed / 10.0

    match_per_share = re.search(r"每\s*股\s*派(?:发)?\s*([0-9]+(?:\.[0-9]+)?)\s*元", text)
    if match_per_share:
        parsed = _safe_float(match_per_share.group(1))
        if parsed is not None and parsed > 0:
            return parsed
    return None


def _extract_cash_dividend_per_share(row: pd.Series) -> Optional[float]:
    """Extract pre-tax cash dividend per share from a row."""
    plan_text = _safe_str(_pick_by_keywords(row, _DIVIDEND_KEYWORD_MAP["plan_text"]))
    # Keep pre-tax semantics; skip explicit after-tax plans unless pre-tax marker exists.
    if "税后" in plan_text and "税前" not in plan_text and "含税" not in plan_text:
        return None

    direct = _safe_float(_pick_by_keywords(row, _DIVIDEND_KEYWORD_MAP["per_share"]))
    if direct is not None and direct > 0:
        return direct
    return _parse_dividend_plan_to_per_share(plan_text)


def _filter_rows_by_code(df: pd.DataFrame, stock_code: str) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame()
    code_cols = [c for c in df.columns if any(k in str(c) for k in ("代码", "股票代码", "证券代码", "symbol", "ts_code"))]
    if not code_cols:
        return df

    target = _normalize_code(stock_code)
    for col in code_cols:
        try:
            series = df[col].astype(str).map(_normalize_code)
            filtered = df[series == target]
            if not filtered.empty:
                return filtered
        except Exception:
            continue
    return pd.DataFrame()


def _normalize_report_date(value: Any) -> Optional[str]:
    parsed = _safe_datetime(value)
    return parsed.date().isoformat() if parsed else None


def _build_dividend_payload(
    dividend_df: pd.DataFrame,
    stock_code: str,
    max_events: int = 5,
) -> Dict[str, Any]:
    work_df = _filter_rows_by_code(dividend_df, stock_code)
    if work_df.empty:
        return {}

    now_date = datetime.now().date()
    ttm_start_date = now_date - timedelta(days=365)
    dedupe_keys = set()
    events: List[Dict[str, Any]] = []

    for _, row in work_df.iterrows():
        if not isinstance(row, pd.Series):
            continue
        ex_dt = _safe_datetime(_pick_by_keywords(row, _DIVIDEND_KEYWORD_MAP["ex_dividend_date"]))
        record_dt = _safe_datetime(_pick_by_keywords(row, _DIVIDEND_KEYWORD_MAP["record_date"]))
        announce_dt = _safe_datetime(_pick_by_keywords(row, _DIVIDEND_KEYWORD_MAP["announce_date"]))
        event_dt = ex_dt or record_dt or announce_dt
        if event_dt is None:
            continue
        event_date = event_dt.date()
        if event_date > now_date:
            continue

        per_share = _extract_cash_dividend_per_share(row)
        if per_share is None or per_share <= 0:
            continue

        dedupe_key = (event_date.isoformat(), round(per_share, 6))
        if dedupe_key in dedupe_keys:
            continue
        dedupe_keys.add(dedupe_key)

        events.append(
            {
                "event_date": event_date.isoformat(),
                "ex_dividend_date": ex_dt.date().isoformat() if ex_dt else None,
                "record_date": record_dt.date().isoformat() if record_dt else None,
                "announcement_date": announce_dt.date().isoformat() if announce_dt else None,
                "cash_dividend_per_share": round(per_share, 6),
                "is_pre_tax": True,
            }
        )

    if not events:
        return {}

    events.sort(key=lambda item: item.get("event_date") or "", reverse=True)
    ttm_events: List[Dict[str, Any]] = []
    for item in events:
        event_dt = _safe_datetime(item.get("event_date"))
        if event_dt is None:
            continue
        event_date = event_dt.date()
        if ttm_start_date <= event_date <= now_date:
            ttm_events.append(item)

    return {
        "events": events[:max(1, max_events)],
        "ttm_event_count": len(ttm_events),
        "ttm_cash_dividend_per_share": (
            round(sum(float(item.get("cash_dividend_per_share") or 0.0) for item in ttm_events), 6)
            if ttm_events else None
        ),
        "coverage": "cash_dividend_pre_tax",
        "as_of": now_date.isoformat(),
    }


def _sorted_report_date_columns(df: pd.DataFrame) -> List[str]:
    """Return YYYYMMDD column names sorted descending."""
    date_cols: List[str] = []
    for col in df.columns:
        col_s = str(col).strip()
        if re.fullmatch(r"\d{8}", col_s):
            date_cols.append(col_s)
    return sorted(date_cols, reverse=True)


def _parse_financial_abstract(df: pd.DataFrame) -> Dict[str, Any]:
    """
    Parse AkShare ``stock_financial_abstract`` pivot table (指标 × 报告期).
    """
    if df is None or df.empty or "指标" not in df.columns:
        return {}

    date_cols = _sorted_report_date_columns(df)
    if not date_cols:
        return {}

    latest_col = date_cols[0]
    prev_col = date_cols[1] if len(date_cols) > 1 else None
    report_date = _normalize_report_date(latest_col)

    def _metric_yoy(keywords: List[str]) -> Tuple[Optional[float], Optional[float]]:
        for _, row in df.iterrows():
            indicator = _safe_str(row.get("指标"))
            if not indicator or not any(k in indicator for k in keywords):
                continue
            latest_val = _safe_float(row.get(latest_col))
            if latest_val is None:
                return None, None
            yoy = None
            if prev_col is not None:
                prev_val = _safe_float(row.get(prev_col))
                if prev_val not in (None, 0):
                    yoy = (latest_val - prev_val) / abs(prev_val) * 100.0
            return latest_val, yoy
        return None, None

    def _metric_value(keywords: List[str]) -> Optional[float]:
        for _, row in df.iterrows():
            indicator = _safe_str(row.get("指标"))
            if indicator and any(k in indicator for k in keywords):
                return _safe_float(row.get(latest_col))
        return None

    revenue, revenue_yoy = _metric_yoy(["营业总收入", "营业收入", "营收"])
    net_profit_parent, profit_yoy = _metric_yoy(["归母净利润", "净利润"])
    operating_cash_flow, _ = _metric_yoy(
        ["经营活动产生的现金流量净额", "经营现金流", "经营活动现金流"]
    )
    roe = _metric_value(["净资产收益率", "ROE"])
    gross_margin = _metric_value(["毛利率", "销售毛利率"])

    growth = {
        "revenue_yoy": revenue_yoy,
        "net_profit_yoy": profit_yoy,
        "roe": roe,
        "gross_margin": gross_margin,
    }
    financial_report = {
        "report_date": report_date,
        "revenue": revenue,
        "net_profit_parent": net_profit_parent,
        "operating_cash_flow": operating_cash_flow,
        "roe": roe,
    }
    payload: Dict[str, Any] = {"growth": growth}
    if any(v is not None for v in financial_report.values()):
        payload["financial_report"] = financial_report
    return payload


def _parse_sina_financial_reports(stock_code: str) -> Dict[str, Any]:
    """Fetch latest Sina financial report rows (profit / balance / cash)."""
    try:
        import akshare as ak
    except Exception:
        return {}

    code = _normalize_code(stock_code)
    report_types = (
        ("利润表", "profit"),
        ("资产负债表", "balance"),
        ("现金流量表", "cash"),
    )
    merged: Dict[str, Any] = {}
    for report_name, key in report_types:
        try:
            df = ak.stock_financial_report_sina(stock=code, symbol=report_name)
        except Exception as exc:
            logger.debug("[fundamental] sina %s failed: %s", report_name, exc)
            continue
        if df is None or df.empty:
            continue
        work_df = df.copy()
        if "报告日" in work_df.columns:
            work_df["_report_dt"] = pd.to_datetime(work_df["报告日"], errors="coerce")
            work_df = work_df.dropna(subset=["_report_dt"]).sort_values("_report_dt")
        row = work_df.iloc[-1] if not work_df.empty else df.iloc[-1]
        merged[f"sina_{key}_report_date"] = _normalize_report_date(
            row.get("报告日") if "报告日" in df.columns else None
        )
        if report_name == "利润表":
            merged["revenue"] = _safe_float(row.get("营业总收入") or row.get("营业收入"))
            merged["net_profit_parent"] = _safe_float(row.get("净利润") or row.get("归母净利润"))
        if report_name == "现金流量表":
            merged["operating_cash_flow"] = _safe_float(
                row.get("经营活动产生的现金流量净额")
                or row.get("经营活动现金流量净额")
            )
    return merged


def _recent_earnings_report_dates(max_items: int = 6) -> List[str]:
    """Build recent quarter-end dates for earnings APIs (newest first)."""
    now = datetime.now()
    anchors: List[datetime] = []
    for year_offset in (0, 1):
        year = now.year - year_offset
        for month, day in ((12, 31), (9, 30), (6, 30), (3, 31)):
            anchors.append(datetime(year, month, day))
    dates = sorted({dt.strftime("%Y%m%d") for dt in anchors if dt <= now}, reverse=True)
    return dates[:max(1, max_items)]


def _extract_latest_row(df: pd.DataFrame, stock_code: str) -> Optional[pd.Series]:
    """
    Select the most relevant row for the given stock.
    """
    if df is None or df.empty:
        return None

    code_cols = [c for c in df.columns if any(k in str(c) for k in ("代码", "股票代码", "证券代码", "ts_code", "symbol"))]
    target = _normalize_code(stock_code)
    if code_cols:
        for col in code_cols:
            try:
                series = df[col].astype(str).map(_normalize_code)
                matched = df[series == target]
                if not matched.empty:
                    return matched.iloc[0]
            except Exception:
                continue
        return None

    # Fallback: use latest row
    return df.iloc[0]


class AkshareFundamentalAdapter:
    """AkShare adapter for fundamentals, capital flow and dragon-tiger signals."""

    def _call_df_candidates(
        self,
        candidates: List[Tuple[str, Dict[str, Any]]],
    ) -> Tuple[Optional[pd.DataFrame], Optional[str], List[str]]:
        errors: List[str] = []
        try:
            import akshare as ak
        except Exception as exc:
            return None, None, [f"import_akshare:{type(exc).__name__}"]

        for func_name, kwargs in candidates:
            fn = getattr(ak, func_name, None)
            if fn is None:
                continue
            try:
                df = fn(**kwargs)
                if isinstance(df, pd.Series):
                    df = df.to_frame().T
                if isinstance(df, pd.DataFrame) and not df.empty:
                    return df, func_name, errors
            except Exception as exc:
                errors.append(f"{func_name}:{type(exc).__name__}")
                continue
        return None, None, errors

    def get_fundamental_bundle(self, stock_code: str) -> Dict[str, Any]:
        """
        Return normalized fundamental blocks from AkShare with partial tolerance.
        """
        result: Dict[str, Any] = {
            "status": "not_supported",
            "growth": {},
            "earnings": {},
            "institution": {},
            "source_chain": [],
            "errors": [],
        }

        # Financial indicators (abstract pivot + Sina reports)
        fin_df, fin_source, fin_errors = self._call_df_candidates([
            ("stock_financial_abstract", {"symbol": stock_code}),
            ("stock_financial_analysis_indicator", {"symbol": stock_code}),
        ])
        result["errors"].extend(fin_errors)
        if fin_source == "stock_financial_abstract" and fin_df is not None:
            abstract_payload = _parse_financial_abstract(fin_df)
            if abstract_payload.get("growth"):
                result["growth"].update(abstract_payload["growth"])
            if abstract_payload.get("financial_report"):
                result["earnings"]["financial_report"] = abstract_payload["financial_report"]
            result["source_chain"].append(f"growth:{fin_source}")
        elif fin_df is not None:
            row = _extract_latest_row(fin_df, stock_code)
            if row is not None:
                revenue_yoy = _safe_float(_pick_by_keywords(row, ["营业收入同比", "营收同比", "收入同比", "同比增长"]))
                profit_yoy = _safe_float(_pick_by_keywords(row, ["净利润同比", "净利同比", "归母净利润同比"]))
                roe = _safe_float(_pick_by_keywords(row, ["净资产收益率", "ROE", "净资产收益"]))
                gross_margin = _safe_float(_pick_by_keywords(row, ["毛利率"]))
                report_date = _normalize_report_date(_pick_by_keywords(row, _DIVIDEND_KEYWORD_MAP["report_date"]))
                revenue = _safe_float(_pick_by_keywords(row, ["营业总收入", "营业收入", "营收"]))
                net_profit_parent = _safe_float(_pick_by_keywords(row, ["归母净利润", "母公司股东净利润", "净利润"]))
                operating_cash_flow = _safe_float(
                    _pick_by_keywords(row, ["经营活动产生的现金流量净额", "经营现金流", "经营活动现金流"])
                )
                result["growth"] = {
                    "revenue_yoy": revenue_yoy,
                    "net_profit_yoy": profit_yoy,
                    "roe": roe,
                    "gross_margin": gross_margin,
                }
                financial_report_payload = {
                    "report_date": report_date,
                    "revenue": revenue,
                    "net_profit_parent": net_profit_parent,
                    "operating_cash_flow": operating_cash_flow,
                    "roe": roe,
                }
                if any(v is not None for v in financial_report_payload.values()):
                    result["earnings"]["financial_report"] = financial_report_payload
                result["source_chain"].append(f"growth:{fin_source}")

        sina_payload = _parse_sina_financial_reports(stock_code)
        if sina_payload:
            fr = dict(result["earnings"].get("financial_report") or {})
            for key in ("report_date", "revenue", "net_profit_parent", "operating_cash_flow", "roe"):
                if fr.get(key) is None and sina_payload.get(key) is not None:
                    fr[key] = sina_payload[key]
            if not fr.get("report_date") and sina_payload.get("sina_profit_report_date"):
                fr["report_date"] = sina_payload["sina_profit_report_date"]
            if any(v is not None for v in fr.values()):
                result["earnings"]["financial_report"] = fr
                result["source_chain"].append("financial_report:stock_financial_report_sina")

        # Earnings forecast (EM APIs require report period date, not stock code)
        forecast_candidates: List[Tuple[str, Dict[str, Any]]] = []
        for report_date in _recent_earnings_report_dates():
            forecast_candidates.append(("stock_yjyg_em", {"date": report_date}))
            forecast_candidates.append(("stock_yjbb_em", {"date": report_date}))
        forecast_df, forecast_source, forecast_errors = self._call_df_candidates(forecast_candidates)
        result["errors"].extend(forecast_errors)
        if forecast_df is not None:
            row = _extract_latest_row(forecast_df, stock_code)
            if row is not None:
                result["earnings"]["forecast_summary"] = _safe_str(
                    _pick_by_keywords(row, ["预告", "业绩变动", "内容", "摘要", "公告"])
                )[:200]
                result["source_chain"].append(f"earnings_forecast:{forecast_source}")

        # Earnings quick report
        quick_df, quick_source, quick_errors = self._call_df_candidates([
            ("stock_yjkb_em", {"symbol": stock_code}),
            ("stock_yjkb_em", {}),
        ])
        result["errors"].extend(quick_errors)
        if quick_df is not None:
            row = _extract_latest_row(quick_df, stock_code)
            if row is not None:
                result["earnings"]["quick_report_summary"] = _safe_str(
                    _pick_by_keywords(row, ["快报", "摘要", "公告", "说明"])
                )[:200]
                result["source_chain"].append(f"earnings_quick:{quick_source}")

        # Dividend details (cash dividend, pre-tax)
        dividend_df, dividend_source, dividend_errors = self._call_df_candidates([
            ("stock_fhps_detail_em", {"symbol": stock_code}),
            ("stock_history_dividend_detail", {"symbol": stock_code, "indicator": "分红", "date": ""}),
            ("stock_dividend_cninfo", {"symbol": stock_code}),
        ])
        result["errors"].extend(dividend_errors)
        if dividend_df is not None:
            dividend_payload = _build_dividend_payload(dividend_df, stock_code, max_events=5)
            if dividend_payload:
                result["earnings"]["dividend"] = dividend_payload
                result["source_chain"].append(f"dividend:{dividend_source}")

        # Institution / top shareholders
        inst_df, inst_source, inst_errors = self._call_df_candidates([
            ("stock_institute_hold", {}),
            ("stock_institute_recommend", {}),
        ])
        result["errors"].extend(inst_errors)
        if inst_df is not None:
            row = _extract_latest_row(inst_df, stock_code)
            if row is not None:
                inst_change = _safe_float(_pick_by_keywords(row, ["增减", "变化", "变动", "持股变化"]))
                result["institution"]["institution_holding_change"] = inst_change
                result["source_chain"].append(f"institution:{inst_source}")

        top10_df, top10_source, top10_errors = self._call_df_candidates([
            ("stock_gdfx_top_10_em", {"symbol": stock_code}),
            ("stock_gdfx_top_10_em", {}),
            ("stock_zh_a_gdhs_detail_em", {"symbol": stock_code}),
            ("stock_zh_a_gdhs_detail_em", {}),
        ])
        result["errors"].extend(top10_errors)
        if top10_df is not None:
            row = _extract_latest_row(top10_df, stock_code)
            if row is not None:
                holder_change = _safe_float(_pick_by_keywords(row, ["增减", "变化", "持股变化", "变动"]))
                result["institution"]["top10_holder_change"] = holder_change
                result["source_chain"].append(f"top10:{top10_source}")

        nb = self.get_northbound_holding(stock_code)
        if isinstance(nb, dict) and nb.get("status") == "partial":
            result["institution"]["northbound"] = {
                k: nb.get(k)
                for k in ("hold_ratio", "hold_shares", "hold_market_value")
                if nb.get(k) is not None
            }
            result["source_chain"].extend(nb.get("source_chain") or [])

        has_content = bool(result["growth"] or result["earnings"] or result["institution"])
        result["status"] = "partial" if has_content else "not_supported"
        return result

    def get_capital_flow(self, stock_code: str, top_n: int = 5) -> Dict[str, Any]:
        """
        Return stock + sector capital flow.
        """
        result: Dict[str, Any] = {
            "status": "not_supported",
            "stock_flow": {},
            "sector_rankings": {"top": [], "bottom": []},
            "source_chain": [],
            "errors": [],
        }

        em_market = _ashare_em_market_tag(stock_code)
        stock_df, stock_source, stock_errors = self._call_df_candidates([
            ("stock_individual_fund_flow", {"stock": stock_code, "market": em_market}),
            ("stock_individual_fund_flow", {"symbol": stock_code, "market": em_market}),
            ("stock_main_fund_flow", {"symbol": stock_code}),
            ("stock_main_fund_flow", {}),
        ])
        result["errors"].extend(stock_errors)
        if stock_df is not None:
            flow_payload = _parse_individual_fund_flow_df(stock_df)
            if not flow_payload and stock_source == "stock_individual_fund_flow":
                row = _extract_latest_row(stock_df, stock_code)
                if row is not None:
                    flow_payload = {
                        "main_net_inflow": _safe_float(
                            _pick_by_keywords(row, ["主力净流入", "净流入", "净额"])
                        ),
                        "inflow_5d": _safe_float(_pick_by_keywords(row, ["5日", "五日"])),
                        "inflow_10d": _safe_float(_pick_by_keywords(row, ["10日", "十日"])),
                    }
            if flow_payload.get("main_net_inflow") is not None:
                result["stock_flow"] = flow_payload
                result["source_chain"].append(f"capital_stock:{stock_source}")

        sector_df, sector_source, sector_errors = self._call_df_candidates([
            ("stock_sector_fund_flow_rank", {}),
            ("stock_sector_fund_flow_summary", {}),
        ])
        result["errors"].extend(sector_errors)
        if sector_df is not None:
            name_col = next((c for c in sector_df.columns if any(k in str(c) for k in ("板块", "行业", "名称", "name"))), None)
            flow_col = next((c for c in sector_df.columns if any(k in str(c) for k in ("净流入", "主力", "flow", "净额"))), None)
            if name_col and flow_col:
                work_df = sector_df[[name_col, flow_col]].copy()
                work_df[flow_col] = pd.to_numeric(work_df[flow_col], errors="coerce")
                work_df = work_df.dropna(subset=[flow_col])
                top_df = work_df.nlargest(top_n, flow_col)
                bottom_df = work_df.nsmallest(top_n, flow_col)
                result["sector_rankings"] = {
                    "top": [{"name": _safe_str(r[name_col]), "net_inflow": float(r[flow_col])} for _, r in top_df.iterrows()],
                    "bottom": [{"name": _safe_str(r[name_col]), "net_inflow": float(r[flow_col])} for _, r in bottom_df.iterrows()],
                }
                result["source_chain"].append(f"capital_sector:{sector_source}")

        has_content = bool(result["stock_flow"] or result["sector_rankings"]["top"] or result["sector_rankings"]["bottom"])
        if not result["stock_flow"]:
            try:
                from data_provider.adata_bridge import (
                    fetch_capital_flow_daily,
                    is_adata_available,
                    parse_capital_flow_summary,
                )

                if is_adata_available():
                    adf = fetch_capital_flow_daily(stock_code, days=15)
                    summary = parse_capital_flow_summary(adf)
                    if summary.get("main_net_inflow") is not None:
                        result["stock_flow"] = summary
                        result["source_chain"].append("capital_stock:adata")
                        has_content = True
            except Exception as exc:
                result["errors"].append(f"adata_capital_flow:{exc}")

        if not result["stock_flow"]:
            try:
                from data_provider.eastmoney_skill_bridge import (
                    fetch_fund_flow_via_browser,
                    fund_flow_to_stock_flow_payload,
                    is_eastmoney_skill_browser_enabled,
                )

                if is_eastmoney_skill_browser_enabled():
                    br = fetch_fund_flow_via_browser(stock_code)
                    if br.get("success"):
                        payload = fund_flow_to_stock_flow_payload(br)
                        if payload.get("main_net_ratio_pct") is not None or payload.get(
                            "main_net_inflow_text"
                        ):
                            result["stock_flow"] = payload
                            result["source_chain"].append("capital_stock:eastmoney_skill_browser")
                            has_content = True
            except Exception as exc:
                result["errors"].append(f"eastmoney_skill_browser:{exc}")

        if not result["stock_flow"]:
            try:
                from data_provider.tushare_moneyflow import fetch_moneyflow_summary

                ts_flow = fetch_moneyflow_summary(stock_code)
                if ts_flow.get("status") == "partial" and ts_flow.get("main_net_inflow") is not None:
                    result["stock_flow"] = {
                        "main_net_inflow": ts_flow.get("main_net_inflow"),
                        "main_net_ratio_pct": ts_flow.get("main_net_ratio_pct"),
                        "inflow_5d": ts_flow.get("inflow_5d"),
                        "unit": ts_flow.get("unit"),
                        "trade_date": ts_flow.get("trade_date"),
                    }
                    result["source_chain"].append("capital_stock:tushare_moneyflow")
                    has_content = True
            except Exception as exc:
                result["errors"].append(f"tushare_moneyflow:{exc}")

        result["status"] = "partial" if has_content else "not_supported"
        return result

    def get_northbound_holding(self, stock_code: str) -> Dict[str, Any]:
        """北向持股（AkShare stock_hsgt_*，fail-open）。"""
        result: Dict[str, Any] = {
            "status": "not_supported",
            "hold_ratio": None,
            "hold_shares": None,
            "hold_market_value": None,
            "source_chain": [],
            "errors": [],
        }
        code = _normalize_code(stock_code)
        df, source, errors = self._call_df_candidates([
            ("stock_hsgt_individual_em", {"symbol": code}),
            ("stock_hsgt_hold_stock_em", {"symbol": code, "indicator": "今日排行"}),
        ])
        result["errors"].extend(errors)
        if df is not None and not df.empty:
            row = _extract_latest_row(df, code)
            if row is not None:
                result["hold_ratio"] = _safe_float(
                    _pick_by_keywords(row, ["持股占比", "占流通股", "占比", "比例"])
                )
                result["hold_shares"] = _safe_float(
                    _pick_by_keywords(row, ["持股数量", "持股数", "持股市值", "数量"])
                )
                result["hold_market_value"] = _safe_float(
                    _pick_by_keywords(row, ["持股市值", "市值", "市值(元)"])
                )
                if any(
                    result.get(k) is not None
                    for k in ("hold_ratio", "hold_shares", "hold_market_value")
                ):
                    result["status"] = "partial"
                    result["source_chain"].append(f"northbound:{source}")
        return result

    def get_dragon_tiger_flag(self, stock_code: str, lookback_days: int = 20) -> Dict[str, Any]:
        """
        Return dragon-tiger signal in lookback window.
        """
        result: Dict[str, Any] = {
            "status": "not_supported",
            "is_on_list": False,
            "recent_count": 0,
            "latest_date": None,
            "source_chain": [],
            "errors": [],
        }

        df, source, errors = self._call_df_candidates([
            ("stock_lhb_stock_statistic_em", {}),
            ("stock_lhb_detail_em", {}),
            ("stock_lhb_jgmmtj_em", {}),
        ])
        result["errors"].extend(errors)
        if df is None:
            return result

        # Try code filter
        code_cols = [c for c in df.columns if any(k in str(c) for k in ("代码", "股票代码", "证券代码"))]
        target = _normalize_code(stock_code)
        matched = pd.DataFrame()
        for col in code_cols:
            try:
                series = df[col].astype(str).map(_normalize_code)
                cur = df[series == target]
                if not cur.empty:
                    matched = cur
                    break
            except Exception:
                continue
        if matched.empty:
            result["source_chain"].append(f"dragon_tiger:{source}")
            result["status"] = "ok" if code_cols else "partial"
            return result

        date_col = next((c for c in matched.columns if any(k in str(c) for k in ("日期", "上榜", "交易日", "time"))), None)
        parsed_dates: List[datetime] = []
        if date_col is not None:
            for val in matched[date_col].astype(str).tolist():
                try:
                    parsed_dates.append(pd.to_datetime(val).to_pydatetime())
                except Exception:
                    continue
        now = datetime.now()
        start = now - timedelta(days=max(1, lookback_days))
        recent_dates = [d for d in parsed_dates if start <= d <= now]

        result["is_on_list"] = bool(recent_dates)
        result["recent_count"] = len(recent_dates) if recent_dates else int(len(matched))
        result["latest_date"] = max(recent_dates).date().isoformat() if recent_dates else (
            max(parsed_dates).date().isoformat() if parsed_dates else None
        )
        result["status"] = "ok"
        result["source_chain"].append(f"dragon_tiger:{source}")
        return result
