# -*- coding: utf-8 -*-
"""
a-stock-data V3.1 全量 HTTP/TCP 端点（来源 simonlin1212/a-stock-data SKILL.md）。

本模块实现上游 28 个端点的直连调用；不含业务 fallback。
"""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import time
import uuid
from datetime import datetime, timedelta, timezone
from io import StringIO
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import requests

logger = logging.getLogger(__name__)

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
_DATACENTER_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
_REPORT_API = "https://reportapi.eastmoney.com/report/list"
_PDF_TPL = "https://pdf.dfcfw.com/pdf/H3_{info_code}_1.pdf"
_HSGT_HEADERS = {
    "User-Agent": UA,
    "Host": "data.hexin.cn",
    "Referer": "https://data.hexin.cn/",
}
_BAIDU_PAE_HEADERS = {
    "Host": "finance.pae.baidu.com",
    "User-Agent": UA,
    "Accept": "application/vnd.finance-web.v1+json",
    "Origin": "https://gushitong.baidu.com",
    "Referer": "https://gushitong.baidu.com/",
}
_CN_TZ = timezone(timedelta(hours=8))

# 28 端点注册表 id → (layer, description, needs_code)
ENDPOINT_CATALOG: Dict[str, Dict[str, Any]] = {
    "mootdx_bars": {"layer": 1, "desc": "mootdx K线", "needs_code": True},
    "mootdx_quotes": {"layer": 1, "desc": "mootdx 五档实时", "needs_code": True},
    "mootdx_transaction": {"layer": 1, "desc": "mootdx 逐笔", "needs_code": True},
    "tencent_quote": {"layer": 1, "desc": "腾讯行情", "needs_code": True},
    "baidu_kline_ma": {"layer": 1, "desc": "百度K线+MA", "needs_code": True},
    "eastmoney_reports": {"layer": 2, "desc": "东财研报列表", "needs_code": True},
    "ths_eps_forecast": {"layer": 2, "desc": "同花顺一致预期", "needs_code": True},
    "iwencai_search": {"layer": 2, "desc": "iwencai语义搜索", "needs_code": False},
    "ths_hot_reason": {"layer": 3, "desc": "同花顺热点归因", "needs_code": False},
    "hsgt_realtime": {"layer": 3, "desc": "北向分钟实时", "needs_code": False},
    "northbound_history": {"layer": 3, "desc": "北向历史CSV", "needs_code": False},
    "baidu_concept_blocks": {"layer": 3, "desc": "百度概念归属", "needs_code": True},
    "eastmoney_fund_flow_minute": {"layer": 3, "desc": "个股分钟资金流", "needs_code": True},
    "dragon_tiger_board": {"layer": 3, "desc": "个股龙虎榜", "needs_code": True},
    "daily_dragon_tiger": {"layer": 3, "desc": "全市场龙虎榜", "needs_code": False},
    "lockup_expiry": {"layer": 3, "desc": "限售解禁", "needs_code": True},
    "industry_comparison": {"layer": 3, "desc": "行业涨跌排名", "needs_code": False},
    "margin_trading": {"layer": 4, "desc": "融资融券", "needs_code": True},
    "block_trade": {"layer": 4, "desc": "大宗交易", "needs_code": True},
    "holder_num_change": {"layer": 4, "desc": "股东户数", "needs_code": True},
    "dividend_history": {"layer": 4, "desc": "分红送转", "needs_code": True},
    "stock_fund_flow_120d": {"layer": 4, "desc": "120日资金流", "needs_code": True},
    "eastmoney_stock_news": {"layer": 5, "desc": "东财个股新闻", "needs_code": True},
    "cls_telegraph": {"layer": 5, "desc": "财联社电报", "needs_code": False},
    "eastmoney_global_news": {"layer": 5, "desc": "东财7x24", "needs_code": False},
    "mootdx_finance": {"layer": 6, "desc": "mootdx财务37字段", "needs_code": True},
    "mootdx_f10": {"layer": 6, "desc": "mootdx F10", "needs_code": True},
    "eastmoney_stock_info": {"layer": 6, "desc": "东财个股信息", "needs_code": True},
    "sina_financial_report": {"layer": 6, "desc": "新浪财报三表", "needs_code": True},
    "cninfo_announcements": {"layer": 7, "desc": "巨潮公告", "needs_code": True},
}


# 指数代码与腾讯前缀（000001=上证 sh，非 sz 平安银行）
_CN_INDEX_PREFIX: Dict[str, str] = {
    "000001": "sh",
    "000016": "sh",
    "000300": "sh",
    "000688": "sh",
    "399001": "sz",
    "399006": "sz",
    "399330": "sz",
    "899050": "bj",
}


def get_prefix(code: str) -> str:
    c = norm_code(code)
    if c in _CN_INDEX_PREFIX:
        return _CN_INDEX_PREFIX[c]
    if c.startswith(("6", "9")):
        return "sh"
    if c.startswith("8"):
        return "bj"
    return "sz"


def norm_code(code: str) -> str:
    s = re.sub(r"[^0-9]", "", str(code or ""))
    return s[-6:].zfill(6) if s else ""


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def northbound_cache_path() -> Path:
    p = _repo_root() / "data" / "a_stock_data" / "northbound_daily.csv"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def eastmoney_datacenter(
    report_name: str,
    *,
    columns: str = "ALL",
    filter_str: str = "",
    page_size: int = 50,
    sort_columns: str = "",
    sort_types: str = "-1",
    session: Optional[requests.Session] = None,
    timeout: float = 15.0,
) -> List[Dict[str, Any]]:
    sess = session or requests.Session()
    params = {
        "reportName": report_name,
        "columns": columns,
        "filter": filter_str,
        "pageNumber": "1",
        "pageSize": str(page_size),
        "sortColumns": sort_columns,
        "sortTypes": sort_types,
        "source": "WEB",
        "client": "WEB",
    }
    r = sess.get(_DATACENTER_URL, params=params, headers={"User-Agent": UA}, timeout=timeout)
    d = r.json()
    if d.get("result") and d["result"].get("data"):
        return list(d["result"]["data"])
    return []


def _mootdx_client() -> Any:
    try:
        from mootdx.quotes import Quotes

        return Quotes.factory(market="std")
    except Exception as exc:
        logger.debug("[AStockEndpoints] mootdx 不可用: %s", exc)
        return None


def _df_to_records(obj: Any) -> Any:
    try:
        import pandas as pd

        if isinstance(obj, pd.DataFrame):
            return obj.replace({float("nan"): None}).to_dict(orient="records")
    except Exception:
        pass
    return obj


# ------------------------------------------------------------------ Layer 1
def mootdx_bars(code: str, *, category: int = 4, offset: int = 10) -> Dict[str, Any]:
    client = _mootdx_client()
    if client is None:
        return {"status": "skipped", "reason": "mootdx_not_installed"}
    try:
        df = client.bars(symbol=norm_code(code), category=category, offset=offset)
        return {"status": "ok", "rows": _df_to_records(df)}
    except Exception as exc:
        return {"status": "error", "error": str(exc)}


def mootdx_quotes(codes: Sequence[str]) -> Dict[str, Any]:
    client = _mootdx_client()
    if client is None:
        return {"status": "skipped", "reason": "mootdx_not_installed"}
    try:
        syms = [norm_code(c) for c in codes if norm_code(c)]
        df = client.quotes(symbol=syms)
        return {"status": "ok", "rows": _df_to_records(df)}
    except Exception as exc:
        return {"status": "error", "error": str(exc)}


def mootdx_transaction(code: str, date: str) -> Dict[str, Any]:
    client = _mootdx_client()
    if client is None:
        return {"status": "skipped", "reason": "mootdx_not_installed"}
    try:
        df = client.transaction(symbol=norm_code(code), date=date.replace("-", ""))
        return {"status": "ok", "rows": _df_to_records(df)}
    except Exception as exc:
        return {"status": "error", "error": str(exc)}


def tencent_quote(codes: Sequence[str], session: Optional[requests.Session] = None) -> Dict[str, Dict[str, Any]]:
    sess = session or requests.Session()
    prefixed: List[str] = []
    for raw in codes:
        c = norm_code(raw)
        if not c:
            continue
        prefixed.append(f"{get_prefix(c)}{c}")
    if not prefixed:
        return {}
    url = "https://qt.gtimg.cn/q=" + ",".join(prefixed)
    r = sess.get(url, timeout=15)
    r.encoding = "gbk"
    result: Dict[str, Dict[str, Any]] = {}
    for line in r.text.strip().split(";"):
        if not line.strip() or "=" not in line or '"' not in line:
            continue
        key = line.split("=")[0].split("_")[-1]
        vals = line.split('"')[1].split("~")
        if len(vals) < 53:
            continue
        code = key[2:]
        try:
            result[code] = {
                "code": code,
                "name": vals[1],
                "price": float(vals[3] or 0),
                "last_close": float(vals[4] or 0),
                "change_pct": float(vals[32] or 0),
                "amount_wan": float(vals[37] or 0),
                "turnover_pct": float(vals[38] or 0),
                "pe_ttm": float(vals[39] or 0),
                "mcap_yi": float(vals[44] or 0) if len(vals) > 44 else 0.0,
                "float_mcap_yi": float(vals[45] or 0) if len(vals) > 45 else 0.0,
                "pb": float(vals[46] or 0),
                "limit_up": float(vals[47] or 0),
                "limit_down": float(vals[48] or 0),
                "vol_ratio": float(vals[49] or 0),
            }
        except (TypeError, ValueError):
            continue
    return result


def baidu_kline_with_ma(code: str, *, is_index: bool = False, session: Optional[requests.Session] = None) -> Dict[str, Any]:
    sess = session or requests.Session()
    c = norm_code(code)
    url = "https://finance.pae.baidu.com/selfselect/getstockquotation"
    params = {
        "all": "1",
        "isIndex": "true" if is_index else "false",
        "isBk": "false",
        "isBlock": "false",
        "isFutures": "false",
        "isStock": "false" if is_index else "true",
        "newFormat": "1",
        "group": "quotation_kline_ab",
        "finClientType": "pc",
        "code": c,
        "start_time": "",
        "ktype": "1",
    }
    r = sess.get(url, params=params, headers=_BAIDU_PAE_HEADERS, timeout=15)
    payload = r.json()
    if str(payload.get("ResultCode", "0")) not in ("0", "0.0"):
        return {
            "status": "fetch_failed",
            "code": c,
            "error": f"baidu ResultCode={payload.get('ResultCode')}",
        }
    md = (payload.get("Result") or {}).get("newMarketData") or {}
    keys = md.get("keys") or []
    parsed: List[Dict[str, Any]] = []
    for row in (md.get("marketData") or "").split(";"):
        if not row.strip():
            continue
        parts = row.split(",")
        if len(parts) >= len(keys):
            parsed.append(dict(zip(keys, parts)))
    last = parsed[-1] if parsed else {}

    def _f(k: str) -> Optional[float]:
        try:
            v = last.get(k)
            return float(v) if v not in (None, "", "-") else None
        except (TypeError, ValueError):
            return None

    daily_tail: List[Dict[str, Any]] = []
    for row in parsed[-25:]:
        try:
            close_v = float(row.get("close") or 0)
        except (TypeError, ValueError):
            close_v = 0.0
        chg: Optional[float] = None
        for key in ("changepercent", "changePercent", "px_change_rate"):
            if key in row and row.get(key) not in (None, "", "-"):
                try:
                    chg = float(row[key])
                    break
                except (TypeError, ValueError):
                    pass
        daily_tail.append(
            {
                "date": str(row.get("time") or row.get("date") or ""),
                "close": round(close_v, 2) if close_v > 0 else None,
                "change_pct": round(chg, 2) if chg is not None else None,
            }
        )

    return {
        "status": "ok" if parsed else "empty",
        "code": c,
        "bars": len(parsed),
        "close": _f("close"),
        "ma5": _f("ma5avgprice"),
        "ma10": _f("ma10avgprice"),
        "ma20": _f("ma20avgprice"),
        "ma60": _f("ma60avgprice"),
        "daily_tail": daily_tail,
    }


# ------------------------------------------------------------------ Layer 2
def eastmoney_reports(code: str, *, max_pages: int = 2, session: Optional[requests.Session] = None) -> List[Dict[str, Any]]:
    sess = session or requests.Session()
    sess.headers.update({"User-Agent": UA, "Referer": "https://data.eastmoney.com/"})
    all_records: List[Dict[str, Any]] = []
    c = norm_code(code)
    for page in range(1, max_pages + 1):
        params = {
            "industryCode": "*",
            "pageSize": "100",
            "industry": "*",
            "rating": "*",
            "ratingChange": "*",
            "beginTime": "2000-01-01",
            "endTime": "2030-01-01",
            "pageNo": str(page),
            "fields": "",
            "qType": "0",
            "orgCode": "",
            "code": c,
            "rcode": "",
            "p": str(page),
            "pageNum": str(page),
            "pageNumber": str(page),
        }
        r = sess.get(_REPORT_API, params=params, timeout=30)
        d = r.json()
        rows = d.get("data") or []
        if not rows:
            break
        all_records.extend(rows)
        if page >= int(d.get("TotalPage") or 1):
            break
        time.sleep(0.2)
    return all_records


def ths_eps_forecast(code: str, session: Optional[requests.Session] = None) -> Dict[str, Any]:
    sess = session or requests.Session()
    c = norm_code(code)
    url = f"https://basic.10jqka.com.cn/new/{c}/worth.html"
    r = sess.get(
        url,
        headers={"User-Agent": UA, "Referer": "https://basic.10jqka.com.cn/"},
        timeout=15,
    )
    r.encoding = "gbk"
    try:
        import pandas as pd

        dfs = pd.read_html(StringIO(r.text))
        for df in dfs:
            cols = [str(x) for x in df.columns]
            if any("每股收益" in x or "均值" in x for x in cols):
                return {"status": "ok", "rows": _df_to_records(df)}
        return {"status": "ok", "rows": _df_to_records(dfs[0]) if dfs else []}
    except Exception as exc:
        return {"status": "error", "error": str(exc)}


def iwencai_search(query: str, *, channel: str = "report", size: int = 10) -> Dict[str, Any]:
    try:
        from dotenv import load_dotenv

        load_dotenv(_repo_root() / ".env")
    except ImportError:
        pass
    key = os.getenv("IWENCAI_API_KEY", "").strip()
    if not key:
        return {"status": "skipped", "reason": "IWENCAI_API_KEY not set"}
    base = os.getenv("IWENCAI_BASE_URL", "https://openapi.iwencai.com")
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
        "X-Claw-Call-Type": "normal",
        "X-Claw-Skill-Id": "report-search",
        "X-Claw-Skill-Version": "2.0.0",
        "X-Claw-Plugin-Id": "none",
        "X-Claw-Plugin-Version": "none",
        "X-Claw-Trace-Id": secrets.token_hex(32),
    }
    payload = {"channels": [channel], "app_id": "AIME_SKILL", "query": query, "size": size}
    try:
        r = requests.post(f"{base}/v1/comprehensive/search", json=payload, headers=headers, timeout=30)
        data = r.json()
        if data.get("status_code", 0) != 0:
            return {"status": "error", "error": data.get("status_msg", r.text[:200])}
        return {"status": "ok", "items": data.get("data") or []}
    except Exception as exc:
        return {"status": "error", "error": str(exc)}


# ------------------------------------------------------------------ Layer 3
def ths_hot_reason(trade_date: Optional[str] = None, session: Optional[requests.Session] = None) -> Dict[str, Any]:
    sess = session or requests.Session()
    date = trade_date or datetime.now(_CN_TZ).strftime("%Y-%m-%d")
    url = (
        f"http://zx.10jqka.com.cn/event/api/getharden/"
        f"date/{date}/orderby/date/orderway/desc/charset/GBK/"
    )
    try:
        r = sess.get(url, headers={"User-Agent": UA}, timeout=10)
        data = r.json()
        if data.get("errocode", 0) != 0:
            return {"status": "error", "error": data.get("errormsg", "ths_hot_reason failed")}
        rows = data.get("data") or []
        return {"status": "ok", "date": date, "count": len(rows), "rows": rows[:200]}
    except Exception as exc:
        return {"status": "error", "error": str(exc)}


def hsgt_realtime(session: Optional[requests.Session] = None) -> Dict[str, Any]:
    sess = session or requests.Session()
    url = "https://data.hexin.cn/market/hsgtApi/method/dayChart/"
    try:
        r = sess.get(url, headers=_HSGT_HEADERS, timeout=10)
        d = r.json()
        times = d.get("time") or []
        hgt = d.get("hgt") or []
        sgt = d.get("sgt") or []
        n = len(times)
        last_hgt = next((v for v in reversed(hgt[:n]) if v is not None), None)
        last_sgt = next((v for v in reversed(sgt[:n]) if v is not None), None)
        if last_hgt is not None or last_sgt is not None:
            save_northbound_snapshot(
                datetime.now(_CN_TZ).strftime("%Y-%m-%d"),
                float(last_hgt or 0),
                float(last_sgt or 0),
            )
        return {
            "status": "ok",
            "points": n,
            "hgt_yi": last_hgt,
            "sgt_yi": last_sgt,
            "total_yi": round((last_hgt or 0) + (last_sgt or 0), 2),
        }
    except Exception as exc:
        return {"status": "error", "error": str(exc)}


def save_northbound_snapshot(date: str, hgt: float, sgt: float) -> None:
    path = northbound_cache_path()
    rows: Dict[str, str] = {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8").strip().split("\n")[1:]:
            parts = line.split(",")
            if len(parts) == 3:
                rows[parts[0]] = line
    rows[date] = f"{date},{hgt},{sgt}"
    path.write_text("date,hgt,sgt\n" + "\n".join(rows[d] for d in sorted(rows.keys())) + "\n", encoding="utf-8")


def load_northbound_history(n: int = 20) -> Dict[str, Any]:
    path = northbound_cache_path()
    if not path.is_file():
        return {"status": "empty", "rows": []}
    lines = path.read_text(encoding="utf-8").strip().split("\n")[1:]
    rows = []
    for line in lines[-n:]:
        parts = line.split(",")
        if len(parts) == 3:
            rows.append({"date": parts[0], "hgt_yi": float(parts[1]), "sgt_yi": float(parts[2])})
    return {"status": "ok", "rows": rows}


def baidu_concept_blocks(code: str, session: Optional[requests.Session] = None) -> Dict[str, Any]:
    sess = session or requests.Session()
    c = norm_code(code)
    url = (
        f"https://finance.pae.baidu.com/api/getrelatedblock"
        f"?code={c}&market=ab&typeCode=all&finClientType=pc"
    )
    try:
        r = sess.get(url, headers=_BAIDU_PAE_HEADERS, timeout=10)
        d = r.json()
        if str(d.get("ResultCode", -1)) not in ("0", "0.0"):
            return {"status": "fetch_failed", "error": f"baidu ResultCode={d.get('ResultCode')}"}
        result: Dict[str, Any] = {"industry": [], "concept": [], "region": [], "concept_tags": []}
        for block in d.get("Result") or []:
            block_type = block.get("type", "")
            for item in block.get("list") or []:
                entry = {
                    "name": item.get("name", ""),
                    "change_pct": item.get("increase", ""),
                    "desc": item.get("desc", ""),
                }
                if "行业" in block_type:
                    result["industry"].append(entry)
                elif "概念" in block_type:
                    result["concept"].append(entry)
                    result["concept_tags"].append(entry["name"])
                elif "地域" in block_type:
                    result["region"].append(entry)
        return {"status": "ok", **result}
    except Exception as exc:
        return {"status": "error", "error": str(exc)}


def eastmoney_fund_flow_minute(code: str, session: Optional[requests.Session] = None) -> List[Dict[str, Any]]:
    sess = session or requests.Session()
    c = norm_code(code)
    secid = f"1.{c}" if c.startswith("6") else f"0.{c}"
    url = "https://push2.eastmoney.com/api/qt/stock/fflow/kline/get"
    params = {
        "secid": secid,
        "klt": 1,
        "fields1": "f1,f2,f3,f7",
        "fields2": "f51,f52,f53,f54,f55,f56,f57",
    }
    headers = {"User-Agent": UA, "Referer": "https://quote.eastmoney.com/", "Origin": "https://quote.eastmoney.com"}
    try:
        r = sess.get(url, params=params, headers=headers, timeout=10)
        rows = []
        for line in (r.json().get("data") or {}).get("klines") or []:
            parts = line.split(",")
            if len(parts) >= 6:
                rows.append(
                    {
                        "time": parts[0],
                        "main_net": float(parts[1]),
                        "small_net": float(parts[2]),
                        "mid_net": float(parts[3]),
                        "large_net": float(parts[4]),
                        "super_net": float(parts[5]),
                    }
                )
        return rows
    except Exception as exc:
        logger.warning("[AStockEndpoints] fund_flow_minute %s: %s", c, exc)
        return []


def dragon_tiger_board(
    code: str,
    trade_date: str,
    *,
    look_back: int = 30,
    session: Optional[requests.Session] = None,
) -> Dict[str, Any]:
    c = norm_code(code)
    start = datetime.strptime(trade_date[:10], "%Y-%m-%d") - timedelta(days=look_back)
    start_str = start.strftime("%Y-%m-%d")
    data = eastmoney_datacenter(
        "RPT_DAILYBILLBOARD_DETAILSNEW",
        filter_str=f'(TRADE_DATE>="{start_str}")(TRADE_DATE<="{trade_date}")(SECURITY_CODE="{c}")',
        page_size=50,
        sort_columns="TRADE_DATE",
        session=session,
    )
    records = []
    for row in data:
        records.append(
            {
                "date": str(row.get("TRADE_DATE", ""))[:10],
                "reason": row.get("EXPLANATION", ""),
                "net_buy_wan": round((row.get("BILLBOARD_NET_AMT") or 0) / 10000, 1),
                "turnover_pct": round(float(row.get("TURNOVERRATE") or 0), 2),
            }
        )
    seats = {"buy": [], "sell": []}
    institution = {"buy_amt": 0.0, "sell_amt": 0.0, "net_amt": 0.0}
    buy_data: List[Dict[str, Any]] = []
    sell_data: List[Dict[str, Any]] = []
    if records:
        latest = records[0]["date"]
        buy_data = eastmoney_datacenter(
            "RPT_BILLBOARD_DAILYDETAILSBUY",
            filter_str=f'(TRADE_DATE="{latest}")(SECURITY_CODE="{c}")',
            page_size=10,
            sort_columns="BUY",
            session=session,
        )
        for row in buy_data[:5]:
            seats["buy"].append(
                {
                    "name": row.get("OPERATEDEPT_NAME", ""),
                    "buy_wan": round((row.get("BUY") or 0) / 10000, 1),
                    "sell_wan": round((row.get("SELL") or 0) / 10000, 1),
                    "net_wan": round((row.get("NET") or 0) / 10000, 1),
                }
            )
        sell_data = eastmoney_datacenter(
            "RPT_BILLBOARD_DAILYDETAILSSELL",
            filter_str=f'(TRADE_DATE="{latest}")(SECURITY_CODE="{c}")',
            page_size=10,
            sort_columns="SELL",
            session=session,
        )
        for row in sell_data[:5]:
            seats["sell"].append(
                {
                    "name": row.get("OPERATEDEPT_NAME", ""),
                    "buy_wan": round((row.get("BUY") or 0) / 10000, 1),
                    "sell_wan": round((row.get("SELL") or 0) / 10000, 1),
                    "net_wan": round((row.get("NET") or 0) / 10000, 1),
                }
            )
        for detail_data, side in ((buy_data, "buy"), (sell_data, "sell")):
            for row in detail_data:
                if str(row.get("OPERATEDEPT_CODE", "")) == "0":
                    amt = (row.get("BUY") or 0) if side == "buy" else (row.get("SELL") or 0)
                    if side == "buy":
                        institution["buy_amt"] += amt
                    else:
                        institution["sell_amt"] += amt
        institution["buy_amt"] = round(institution["buy_amt"] / 10000, 1)
        institution["sell_amt"] = round(institution["sell_amt"] / 10000, 1)
        institution["net_amt"] = round(institution["buy_amt"] - institution["sell_amt"], 1)
    return {"status": "ok", "records": records, "seats": seats, "institution": institution}


def daily_dragon_tiger(trade_date: Optional[str] = None, session: Optional[requests.Session] = None) -> Dict[str, Any]:
    td = trade_date or datetime.now(_CN_TZ).strftime("%Y-%m-%d")
    data = eastmoney_datacenter(
        "RPT_DAILYBILLBOARD_DETAILSNEW",
        filter_str=f"(TRADE_DATE>='{td}')(TRADE_DATE<='{td}')",
        page_size=500,
        sort_columns="BILLBOARD_NET_AMT",
        sort_types="-1",
        session=session,
    )
    stocks = []
    for row in data:
        stocks.append(
            {
                "code": row.get("SECURITY_CODE", ""),
                "name": row.get("SECURITY_NAME_ABBR", ""),
                "reason": row.get("EXPLANATION", ""),
                "change_pct": round(float(row.get("CHANGE_RATE") or 0), 2),
                "net_buy_wan": round((row.get("BILLBOARD_NET_AMT") or 0) / 10000, 1),
            }
        )
    return {"status": "ok", "date": td, "total_records": len(stocks), "stocks": stocks}


def lockup_expiry(code: str, trade_date: str, *, forward_days: int = 90, session: Optional[requests.Session] = None) -> Dict[str, Any]:
    c = norm_code(code)
    history_data = eastmoney_datacenter(
        "RPT_LIFT_STAGE",
        filter_str=f'(SECURITY_CODE="{c}")',
        page_size=15,
        sort_columns="FREE_DATE",
        sort_types="-1",
        session=session,
    )
    history = [
        {
            "date": str(row.get("FREE_DATE", ""))[:10],
            "type": row.get("LIMITED_STOCK_TYPE", ""),
            "shares": row.get("FREE_SHARES_NUM", 0),
            "ratio": row.get("FREE_RATIO", 0),
        }
        for row in history_data
    ]
    end = (datetime.strptime(trade_date[:10], "%Y-%m-%d") + timedelta(days=forward_days)).strftime("%Y-%m-%d")
    upcoming_data = eastmoney_datacenter(
        "RPT_LIFT_STAGE",
        filter_str=f'(SECURITY_CODE="{c}")(FREE_DATE>="{trade_date}")(FREE_DATE<="{end}")',
        page_size=20,
        sort_columns="FREE_DATE",
        sort_types="1",
        session=session,
    )
    upcoming = [
        {
            "date": str(row.get("FREE_DATE", ""))[:10],
            "type": row.get("LIMITED_STOCK_TYPE", ""),
            "shares": row.get("FREE_SHARES_NUM", 0),
            "ratio": row.get("FREE_RATIO", 0),
        }
        for row in upcoming_data
    ]
    return {"status": "ok", "history": history, "upcoming": upcoming}


def industry_comparison(top_n: int = 20, session: Optional[requests.Session] = None) -> Dict[str, Any]:
    sess = session or requests.Session()
    params = {
        "pn": "1",
        "pz": "100",
        "po": "1",
        "np": "1",
        "fltt": "2",
        "invt": "2",
        "fs": "m:90+t:2",
        "fields": "f2,f3,f4,f12,f13,f14,f104,f105,f128,f136,f140,f141,f207",
    }
    try:
        r = sess.get("https://push2.eastmoney.com/api/qt/clist/get", params=params, headers={"User-Agent": UA}, timeout=15)
        items = (r.json().get("data") or {}).get("diff") or []
        rows = [
            {
                "rank": i + 1,
                "name": item.get("f14", ""),
                "change_pct": item.get("f3"),
                "code": item.get("f12", ""),
                "up_count": item.get("f104", 0),
                "down_count": item.get("f105", 0),
                "leader": item.get("f140", ""),
            }
            for i, item in enumerate(items)
        ]
        return {"status": "ok", "top": rows[:top_n], "bottom": rows[-top_n:], "total": len(rows)}
    except Exception as exc:
        return {"status": "error", "error": str(exc)}


def eastmoney_sector_fund_flow_rank(n: int = 10, session: Optional[requests.Session] = None) -> Dict[str, Any]:
    sess = session or requests.Session()
    params = {
        "pn": "1",
        "pz": "100",
        "po": "1",
        "np": "1",
        "fltt": "2",
        "invt": "2",
        "fid": "f62",
        "fs": "m:90+t:2",
        "fields": "f12,f14,f2,f3,f62,f184,f104,f105",
    }
    try:
        r = sess.get("https://push2.eastmoney.com/api/qt/clist/get", params=params, headers={"User-Agent": UA}, timeout=15)
        items = (r.json().get("data") or {}).get("diff") or []
        rows = []
        for item in items:
            main_raw = item.get("f62")
            try:
                main_yi = round(float(main_raw) / 1e8, 2) if main_raw is not None else None
            except (TypeError, ValueError):
                main_yi = None
            rows.append({"name": str(item.get("f14") or ""), "change_pct": item.get("f3"), "main_net_yi": main_yi})
        rows.sort(key=lambda x: x.get("main_net_yi") or 0.0, reverse=True)
        return {"status": "ok", "inflow_top": rows[:n], "inflow_bottom": list(reversed(rows[-n:]))}
    except Exception as exc:
        return {"status": "error", "error": str(exc)}


# ------------------------------------------------------------------ Layer 4
def margin_trading(code: str, *, page_size: int = 30, session: Optional[requests.Session] = None) -> List[Dict[str, Any]]:
    c = norm_code(code)
    data = eastmoney_datacenter(
        "RPTA_WEB_RZRQ_GGMX",
        filter_str=f'(SCODE="{c}")',
        page_size=page_size,
        sort_columns="DATE",
        session=session,
    )
    return [
        {
            "date": str(row.get("DATE", ""))[:10],
            "rzye": row.get("RZYE", 0),
            "rzmre": row.get("RZMRE", 0),
            "rqye": row.get("RQYE", 0),
            "rzrqye": row.get("RZRQYE", 0),
        }
        for row in data
    ]


def block_trade(code: str, *, page_size: int = 20, session: Optional[requests.Session] = None) -> List[Dict[str, Any]]:
    c = norm_code(code)
    data = eastmoney_datacenter(
        "RPT_DATA_BLOCKTRADE",
        filter_str=f'(SECURITY_CODE="{c}")',
        page_size=page_size,
        sort_columns="TRADE_DATE",
        session=session,
    )
    rows = []
    for row in data:
        close = row.get("CLOSE_PRICE") or 0
        deal = row.get("DEAL_PRICE") or 0
        premium = ((deal / close - 1) * 100) if close else 0
        rows.append(
            {
                "date": str(row.get("TRADE_DATE", ""))[:10],
                "price": deal,
                "premium_pct": round(premium, 2),
                "buyer": row.get("BUYER_NAME", ""),
                "seller": row.get("SELLER_NAME", ""),
            }
        )
    return rows


def holder_num_change(code: str, *, page_size: int = 10, session: Optional[requests.Session] = None) -> List[Dict[str, Any]]:
    c = norm_code(code)
    data = eastmoney_datacenter(
        "RPT_HOLDERNUMLATEST",
        filter_str=f'(SECURITY_CODE="{c}")',
        page_size=page_size,
        sort_columns="END_DATE",
        session=session,
    )
    return [
        {
            "date": str(row.get("END_DATE", ""))[:10],
            "holder_num": row.get("HOLDER_NUM", 0),
            "change_ratio": row.get("HOLDER_NUM_RATIO", 0),
            "avg_shares": row.get("AVG_FREE_SHARES", 0),
        }
        for row in data
    ]


def dividend_history(code: str, *, page_size: int = 20, session: Optional[requests.Session] = None) -> List[Dict[str, Any]]:
    c = norm_code(code)
    data = eastmoney_datacenter(
        "RPT_SHAREBONUS_DET",
        filter_str=f'(SECURITY_CODE="{c}")',
        page_size=page_size,
        sort_columns="EX_DIVIDEND_DATE",
        session=session,
    )
    return [
        {
            "date": str(row.get("EX_DIVIDEND_DATE", ""))[:10],
            "bonus_rmb": row.get("PRETAX_BONUS_RMB", 0),
            "transfer_ratio": row.get("TRANSFER_RATIO", 0),
            "bonus_ratio": row.get("BONUS_RATIO", 0),
        }
        for row in data
    ]


def stock_fund_flow_120d(code: str, session: Optional[requests.Session] = None) -> List[Dict[str, Any]]:
    sess = session or requests.Session()
    c = norm_code(code)
    market_code = 1 if c.startswith("6") else 0
    url = "https://push2his.eastmoney.com/api/qt/stock/fflow/daykline/get"
    params = {
        "secid": f"{market_code}.{c}",
        "fields1": "f1,f2,f3,f7",
        "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61,f62,f63,f64,f65",
        "lmt": "120",
    }
    headers = {"User-Agent": UA, "Referer": "https://quote.eastmoney.com/", "Origin": "https://quote.eastmoney.com"}
    try:
        r = sess.get(url, params=params, headers=headers, timeout=15)
        rows = []
        for line in (r.json().get("data") or {}).get("klines") or []:
            parts = line.split(",")
            if len(parts) >= 6:
                rows.append(
                    {
                        "date": parts[0],
                        "main_net": float(parts[1]) if parts[1] != "-" else 0,
                        "small_net": float(parts[2]) if parts[2] != "-" else 0,
                        "super_net": float(parts[5]) if parts[5] != "-" else 0,
                    }
                )
        return rows
    except Exception as exc:
        logger.warning("[AStockEndpoints] stock_fund_flow_120d %s: %s", c, exc)
        return []


# ------------------------------------------------------------------ Layer 5
def eastmoney_stock_news(code: str, *, page_size: int = 20, session: Optional[requests.Session] = None) -> List[Dict[str, Any]]:
    sess = session or requests.Session()
    c = norm_code(code)
    inner = json.dumps(
        {
            "uid": "",
            "keyword": c,
            "type": ["cmsArticleWebOld"],
            "client": "web",
            "clientType": "web",
            "clientVersion": "curr",
            "param": {
                "cmsArticleWebOld": {
                    "searchScope": "default",
                    "sort": "default",
                    "pageIndex": 1,
                    "pageSize": page_size,
                    "preTag": "",
                    "postTag": "",
                }
            },
        },
        separators=(",", ":"),
    )
    try:
        r = sess.get(
            "https://search-api-web.eastmoney.com/search/jsonp",
            params={"cb": "jQuery_news", "param": inner},
            headers={"User-Agent": UA, "Referer": "https://so.eastmoney.com/"},
            timeout=15,
        )
        text = r.text
        json_str = text[text.index("(") + 1 : text.rindex(")")]
        payload = json.loads(json_str)
        articles = (payload.get("result") or {}).get("cmsArticleWebOld") or []
        if isinstance(articles, dict):
            articles = articles.get("list") or []
        if not isinstance(articles, list):
            articles = []
        return [
            {
                "title": re.sub(r"<[^>]+>", "", a.get("title", "")),
                "time": a.get("date", ""),
                "source": a.get("mediaName", ""),
                "url": a.get("url", ""),
            }
            for a in articles
        ]
    except Exception as exc:
        logger.warning("[AStockEndpoints] em_stock_news %s: %s", c, exc)
        return []


def cls_telegraph(page_size: int = 50, session: Optional[requests.Session] = None) -> List[Dict[str, Any]]:
    sess = session or requests.Session()
    try:
        r = sess.get(
            "https://www.cls.cn/nodeapi/telegraphList",
            params={"rn": str(page_size), "page": "1"},
            headers={"User-Agent": UA, "Referer": "https://www.cls.cn/"},
            timeout=10,
        )
        if r.status_code != 200:
            return []
        d = r.json()
        return [
            {
                "title": item.get("title") or item.get("brief") or "",
                "content": item.get("content") or item.get("brief") or "",
                "time": item.get("ctime") or "",
                "source": "财联社",
            }
            for item in (d.get("data") or {}).get("roll_data") or []
        ]
    except Exception:
        return []


def eastmoney_global_news(page_size: int = 50, session: Optional[requests.Session] = None) -> List[Dict[str, Any]]:
    sess = session or requests.Session()
    params = {
        "client": "web",
        "biz": "web_724",
        "fastColumn": "102",
        "sortEnd": "",
        "pageSize": str(page_size),
        "req_trace": str(uuid.uuid4()),
    }
    try:
        r = sess.get(
            "https://np-weblist.eastmoney.com/comm/web/getFastNewsList",
            params=params,
            headers={"User-Agent": UA, "Referer": "https://kuaixun.eastmoney.com/"},
            timeout=10,
        )
        return [
            {"title": item.get("title") or "", "time": item.get("showTime") or "", "source": "东财快讯"}
            for item in (r.json().get("data") or {}).get("fastNewsList") or []
        ]
    except Exception as exc:
        logger.warning("[AStockEndpoints] em_global_news: %s", exc)
        return []


# ------------------------------------------------------------------ Layer 6
def mootdx_finance(code: str) -> Dict[str, Any]:
    client = _mootdx_client()
    if client is None:
        return {"status": "skipped", "reason": "mootdx_not_installed"}
    try:
        df = client.finance(symbol=norm_code(code))
        return {"status": "ok", "rows": _df_to_records(df)}
    except Exception as exc:
        return {"status": "error", "error": str(exc)}


def mootdx_f10(code: str, *, category: str = "最新提示") -> Dict[str, Any]:
    client = _mootdx_client()
    if client is None:
        return {"status": "skipped", "reason": "mootdx_not_installed"}
    try:
        text = client.F10(symbol=norm_code(code), name=category)
        return {"status": "ok", "category": category, "text": (text or "")[:8000]}
    except Exception as exc:
        return {"status": "error", "error": str(exc)}


def eastmoney_stock_info(code: str, session: Optional[requests.Session] = None) -> Dict[str, Any]:
    sess = session or requests.Session()
    c = norm_code(code)
    market_code = 1 if c.startswith("6") else 0
    params = {
        "fltt": "2",
        "invt": "2",
        "fields": "f57,f58,f84,f85,f127,f116,f117,f189,f43",
        "secid": f"{market_code}.{c}",
    }
    try:
        r = sess.get("https://push2.eastmoney.com/api/qt/stock/get", params=params, headers={"User-Agent": UA}, timeout=10)
        d = r.json().get("data") or {}
        return {
            "status": "ok",
            "code": d.get("f57", c),
            "name": d.get("f58", ""),
            "industry": d.get("f127", ""),
            "total_shares": d.get("f84", 0),
            "float_shares": d.get("f85", 0),
            "mcap": d.get("f116", 0),
            "float_mcap": d.get("f117", 0),
            "list_date": str(d.get("f189", "")),
            "price": d.get("f43", 0),
        }
    except Exception as exc:
        return {"status": "error", "error": str(exc)}


def sina_financial_report(code: str, report_type: str = "lrb", session: Optional[requests.Session] = None) -> Dict[str, Any]:
    sess = session or requests.Session()
    c = norm_code(code)
    paper = f"{get_prefix(c)}{c}"
    params = {"paperCode": paper, "source": report_type, "type": "0", "page": "1", "num": "20"}
    try:
        r = sess.get(
            "https://quotes.sina.cn/cn/api/openapi.php/CompanyFinanceService.getFinanceReport2022",
            params=params,
            headers={"User-Agent": UA},
            timeout=15,
        )
        result = (r.json().get("result") or {}).get("data") or {}
        items = result.get(report_type, [])
        return {"status": "ok", "report_type": report_type, "rows": items if isinstance(items, list) else []}
    except Exception as exc:
        return {"status": "error", "error": str(exc)}


# ------------------------------------------------------------------ Layer 7
def cninfo_announcements(code: str, *, page_size: int = 30, session: Optional[requests.Session] = None) -> List[Dict[str, Any]]:
    sess = session or requests.Session()
    c = norm_code(code)
    if c.startswith("6"):
        org_id = f"gssh0{c}"
    elif c.startswith(("8", "4")):
        org_id = f"gsbj0{c}"
    else:
        org_id = f"gssz0{c}"
    payload = {
        "stock": f"{c},{org_id}",
        "tabName": "fulltext",
        "pageSize": str(page_size),
        "pageNum": "1",
        "column": "",
        "category": "",
        "plate": "",
        "seDate": "",
        "searchkey": "",
        "secid": "",
        "sortName": "",
        "sortType": "",
        "isHLtitle": "true",
    }
    headers = {
        "User-Agent": UA,
        "Content-Type": "application/x-www-form-urlencoded",
        "Referer": "https://www.cninfo.com.cn/new/disclosure",
        "Origin": "https://www.cninfo.com.cn",
    }
    try:
        r = sess.post("https://www.cninfo.com.cn/new/hisAnnouncement/query", data=payload, headers=headers, timeout=15)
        rows = []
        for item in r.json().get("announcements") or []:
            ts = item.get("announcementTime")
            if isinstance(ts, (int, float)):
                dt = datetime.fromtimestamp(ts / 1000, tz=_CN_TZ).strftime("%Y-%m-%d")
            else:
                dt = str(ts)[:10] if ts else ""
            rows.append(
                {
                    "title": item.get("announcementTitle", ""),
                    "type": item.get("announcementTypeName", ""),
                    "date": dt,
                }
            )
        return rows
    except Exception as exc:
        logger.warning("[AStockEndpoints] cninfo %s: %s", c, exc)
        return []


def probe_endpoint(
    endpoint_id: str,
    *,
    sample_code: str = "600519",
    trade_date: str = "",
    session: Optional[requests.Session] = None,
) -> Dict[str, Any]:
    """调用单个端点并返回摘要（用于 smoke test）。"""
    td = trade_date or datetime.now(_CN_TZ).strftime("%Y-%m-%d")
    c = norm_code(sample_code)
    sess = session
    started = time.time()
    try:
        if endpoint_id == "mootdx_bars":
            out = mootdx_bars(c)
        elif endpoint_id == "mootdx_quotes":
            out = mootdx_quotes([c])
        elif endpoint_id == "mootdx_transaction":
            out = mootdx_transaction(c, td.replace("-", ""))
        elif endpoint_id == "tencent_quote":
            q = tencent_quote([c, "000001"], session=sess)
            out = {"status": "ok", "count": len(q)}
        elif endpoint_id == "baidu_kline_ma":
            out = baidu_kline_with_ma(c, session=sess)
        elif endpoint_id == "eastmoney_reports":
            rows = eastmoney_reports(c, max_pages=1, session=sess)
            out = {"status": "ok", "count": len(rows)}
        elif endpoint_id == "ths_eps_forecast":
            out = ths_eps_forecast(c, session=sess)
        elif endpoint_id == "iwencai_search":
            out = iwencai_search("电力 研报", size=5)
        elif endpoint_id == "ths_hot_reason":
            out = ths_hot_reason(td, session=sess)
        elif endpoint_id == "hsgt_realtime":
            out = hsgt_realtime(session=sess)
        elif endpoint_id == "northbound_history":
            out = load_northbound_history(10)
        elif endpoint_id == "baidu_concept_blocks":
            out = baidu_concept_blocks(c, session=sess)
        elif endpoint_id == "eastmoney_fund_flow_minute":
            rows = eastmoney_fund_flow_minute(c, session=sess)
            out = {"status": "ok" if rows else "empty", "count": len(rows)}
        elif endpoint_id == "dragon_tiger_board":
            out = dragon_tiger_board(c, td, session=sess)
        elif endpoint_id == "daily_dragon_tiger":
            out = daily_dragon_tiger(td, session=sess)
        elif endpoint_id == "lockup_expiry":
            out = lockup_expiry(c, td, session=sess)
        elif endpoint_id == "industry_comparison":
            out = industry_comparison(10, session=sess)
        elif endpoint_id == "margin_trading":
            rows = margin_trading(c, page_size=5, session=sess)
            out = {"status": "ok", "count": len(rows)}
        elif endpoint_id == "block_trade":
            rows = block_trade(c, page_size=5, session=sess)
            out = {"status": "ok", "count": len(rows)}
        elif endpoint_id == "holder_num_change":
            rows = holder_num_change(c, page_size=5, session=sess)
            out = {"status": "ok", "count": len(rows)}
        elif endpoint_id == "dividend_history":
            rows = dividend_history(c, page_size=5, session=sess)
            out = {"status": "ok", "count": len(rows)}
        elif endpoint_id == "stock_fund_flow_120d":
            rows = stock_fund_flow_120d(c, session=sess)
            out = {"status": "ok", "count": len(rows)}
        elif endpoint_id == "eastmoney_stock_news":
            rows = eastmoney_stock_news(c, page_size=5, session=sess)
            out = {"status": "ok", "count": len(rows)}
        elif endpoint_id == "cls_telegraph":
            rows = cls_telegraph(10, session=sess)
            out = {"status": "ok" if rows else "empty", "count": len(rows)}
        elif endpoint_id == "eastmoney_global_news":
            rows = eastmoney_global_news(10, session=sess)
            out = {"status": "ok", "count": len(rows)}
        elif endpoint_id == "mootdx_finance":
            out = mootdx_finance(c)
        elif endpoint_id == "mootdx_f10":
            out = mootdx_f10(c)
        elif endpoint_id == "eastmoney_stock_info":
            out = eastmoney_stock_info(c, session=sess)
        elif endpoint_id == "sina_financial_report":
            out = sina_financial_report(c, "lrb", session=sess)
        elif endpoint_id == "cninfo_announcements":
            rows = cninfo_announcements(c, page_size=5, session=sess)
            out = {"status": "ok", "count": len(rows)}
        else:
            out = {"status": "error", "error": f"unknown endpoint {endpoint_id}"}
    except Exception as exc:
        out = {"status": "error", "error": str(exc)[:300]}
    elapsed = round(time.time() - started, 3)
    if isinstance(out, dict):
        status = out.get("status") or "ok"
    elif isinstance(out, list):
        status = "ok" if out else "empty"
    else:
        status = "ok" if out else "empty"
    if status in ("fetch_failed",):
        status = "fetch_failed"
    return {
        "endpoint": endpoint_id,
        "layer": ENDPOINT_CATALOG.get(endpoint_id, {}).get("layer"),
        "status": status,
        "elapsed_s": elapsed,
        "sample": _summarize(out),
    }


def _summarize(out: Any, *, max_len: int = 400) -> Any:
    if isinstance(out, dict):
        slim = {k: out[k] for k in list(out.keys())[:12]}
        s = json.dumps(slim, ensure_ascii=False, default=str)
        return slim if len(s) <= max_len else {"keys": list(out.keys())[:20], "preview": s[:max_len]}
    if isinstance(out, list):
        return {"count": len(out), "head": out[:2]}
    return out


def probe_all_endpoints(
    *,
    sample_code: str = "600519",
    trade_date: str = "",
    session: Optional[requests.Session] = None,
) -> Dict[str, Any]:
    """探测全部 28+ 端点，返回汇总报告。"""
    sess = session or requests.Session()
    td = trade_date or datetime.now(_CN_TZ).strftime("%Y-%m-%d")
    results: Dict[str, Any] = {}
    ok = err = skip = empty = 0
    for eid in ENDPOINT_CATALOG:
        row = probe_endpoint(eid, sample_code=sample_code, trade_date=td, session=sess)
        results[eid] = row
        st = row.get("status")
        if st == "ok":
            ok += 1
        elif st == "skipped":
            skip += 1
        elif st in ("empty", "fetch_failed"):
            empty += 1
        else:
            err += 1
        time.sleep(0.15)
    return {
        "trade_date": td,
        "sample_code": norm_code(sample_code),
        "total": len(ENDPOINT_CATALOG),
        "ok": ok,
        "empty": empty,
        "error": err,
        "skipped": skip,
        "endpoints": results,
        "probed_at": datetime.now(_CN_TZ).isoformat(timespec="seconds"),
    }
