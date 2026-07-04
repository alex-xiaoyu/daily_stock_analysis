# -*- coding: utf-8 -*-
"""沪深交易所官方日成交额（历史日）与大盘缓存可信度校验。"""

from __future__ import annotations

import logging
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)
_CN_TZ = timezone(timedelta(hours=8))

# 全 A spot 汇总与同花顺「两市股票」口径通常差几百~一两千亿；超过则视为脏缓存
_MAX_SPOT_VS_EXCHANGE_GAP_YI = 2500.0


def bar_date_to_yyyymmdd(bar_date: str) -> str:
    return str(bar_date or "").strip()[:10].replace("-", "")


def trading_date_from_iso(iso_ts: str) -> Optional[str]:
    """从 ISO 时间戳取北京时间交易日 YYYY-MM-DD。"""
    text = str(iso_ts or "").strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=_CN_TZ)
        return dt.astimezone(_CN_TZ).date().isoformat()
    except (TypeError, ValueError):
        return None


def is_live_market_stats_applicable(bar_date: str, fetched_at: Optional[str]) -> bool:
    """live get_market_stats 仅适用于 fetched_at 与 bar_date 为同一交易日。"""
    bd = str(bar_date or "").strip()[:10]
    fd = trading_date_from_iso(fetched_at or "")
    return bool(bd and fd and bd == fd)


def assess_market_stats_trust(
    bar_date: str,
    market_stats: Optional[Dict[str, Any]],
    fetched_at: Optional[str],
    *,
    exchange_amount_yi: Optional[float] = None,
) -> Dict[str, Any]:
    """评估 market_stats.total_amount 是否可信。"""
    stats = dict(market_stats or {})
    total = _safe_float(stats.get("total_amount"))
    reasons: List[str] = []
    trusted = True

    if total is None or total <= 0:
        trusted = False
        reasons.append("missing_total_amount")

    if not is_live_market_stats_applicable(bar_date, fetched_at):
        trusted = False
        reasons.append(
            f"fetched_at({trading_date_from_iso(fetched_at or '')}) != bar_date({bar_date})"
        )

    if exchange_amount_yi is not None and exchange_amount_yi > 0 and total is not None:
        gap = abs(total - exchange_amount_yi)
        if gap > _MAX_SPOT_VS_EXCHANGE_GAP_YI:
            trusted = False
            reasons.append(
                f"spot_vs_exchange_gap={round(gap, 0)}yi"
                f"(spot={round(total, 0)}, exchange={round(exchange_amount_yi, 0)})"
            )

    return {
        "trusted": trusted,
        "reasons": reasons,
        "fetched_trading_day": trading_date_from_iso(fetched_at or ""),
        "bar_date": str(bar_date or "").strip()[:10],
    }


def fetch_official_two_market_amount_yi(bar_date: str) -> Optional[Dict[str, Any]]:
    """
    拉取沪深交易所「股票」类成交金额之和（亿元）。

    - 上交所 stock_sse_deal_daily：股票列单位为亿元
    - 深交所 stock_szse_summary：股票行成交金额单位为「元」
    """
    ymd = bar_date_to_yyyymmdd(bar_date)
    if len(ymd) != 8:
        return None

    sse_yi: Optional[float] = None
    sz_yi: Optional[float] = None
    errors: List[str] = []

    try:
        import akshare as ak

        sse_df = ak.stock_sse_deal_daily(date=ymd)
        row = sse_df[sse_df["单日情况"] == "成交金额"]
        if not row.empty:
            sse_yi = _safe_float(row["股票"].iloc[0])
    except Exception as exc:
        errors.append(f"sse:{exc}")

    try:
        import akshare as ak

        sz_df = ak.stock_szse_summary(date=ymd)
        stock_row = sz_df[sz_df["证券类别"].astype(str).str.strip() == "股票"]
        if not stock_row.empty:
            sz_yuan = _safe_float(stock_row["成交金额"].iloc[0])
            if sz_yuan is not None:
                sz_yi = sz_yuan / 1e8
    except Exception as exc:
        errors.append(f"szse:{exc}")

    if sse_yi is None or sz_yi is None:
        logger.warning(
            "[TurnoverHistory] 交易所成交额不完整 bar=%s sse=%s sz=%s err=%s",
            bar_date,
            sse_yi,
            sz_yi,
            "; ".join(errors),
        )
        return None

    total = round(sse_yi + sz_yi, 2)
    return {
        "bar_date": str(bar_date).strip()[:10],
        "total_amount_yi": total,
        "sse_stock_amount_yi": round(sse_yi, 2),
        "szse_stock_amount_yi": round(sz_yi, 2),
        "source": "exchange_sse_szse_stock",
        "errors": errors,
    }


def resolve_total_amount_yi_for_bar_date(
    bar_date: str,
    *,
    market_stats: Optional[Dict[str, Any]] = None,
    fetched_at: Optional[str] = None,
    prefer_exchange: bool = False,
) -> Dict[str, Any]:
    """
    解析某日全市场/两市成交额（亿元）及来源。

    历史日优先交易所官方口径；当日 live spot 仅在 fetched_at 与 bar_date 一致时采用。
    """
    bd = str(bar_date or "").strip()[:10]
    exchange = fetch_official_two_market_amount_yi(bd)
    ex_yi = _safe_float((exchange or {}).get("total_amount_yi"))

    stats = dict(market_stats or {})
    spot_yi = _safe_float(stats.get("total_amount"))
    trust = assess_market_stats_trust(bd, stats, fetched_at, exchange_amount_yi=ex_yi)

    if prefer_exchange and ex_yi is not None:
        return _pack_amount(bd, ex_yi, "exchange_sse_szse_stock", trust, exchange, spot_yi)

    if trust.get("trusted") and spot_yi is not None:
        return _pack_amount(
            bd,
            spot_yi,
            str(stats.get("total_amount_source") or "spot_live"),
            trust,
            exchange,
            spot_yi,
        )

    if ex_yi is not None:
        return _pack_amount(bd, ex_yi, "exchange_sse_szse_stock", trust, exchange, spot_yi)

    if spot_yi is not None:
        return _pack_amount(
            bd,
            spot_yi,
            "spot_untrusted_fallback",
            trust,
            exchange,
            spot_yi,
        )

    return {
        "bar_date": bd,
        "total_amount_yi": None,
        "source": "missing",
        "trust": trust,
        "exchange": exchange,
        "spot_amount_yi": spot_yi,
    }


def build_amount_history_trusted(
    bar_date: str,
    *,
    market_dir,
    lookback: int = 25,
) -> List[Dict[str, Any]]:
    """构建用于环比的成交额历史（跳过/修正不可信缓存）。"""
    from pathlib import Path

    root = Path(market_dir)
    rows: List[Dict[str, Any]] = []
    for path in sorted(root.glob("2026-*.json")):
        try:
            data = __import__("json").loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        bd = str(data.get("bar_date") or path.stem)[:10]
        if bd > bar_date:
            continue
        stats = data.get("market_stats") or {}
        resolved = resolve_total_amount_yi_for_bar_date(
            bd,
            market_stats=stats,
            fetched_at=str(data.get("fetched_at") or ""),
        )
        yi = _safe_float(resolved.get("total_amount_yi"))
        if yi is None:
            continue
        rows.append(
            {
                "bar_date": bd,
                "total_amount_yi": round(yi, 0),
                "amount_source": resolved.get("source"),
                "amount_trusted": (resolved.get("trust") or {}).get("trusted"),
            }
        )
    rows.sort(key=lambda x: x["bar_date"])
    return rows[-lookback:]


def patch_market_stats_amount(
    bar_date: str,
    market_stats: Optional[Dict[str, Any]],
    fetched_at: Optional[str],
) -> Dict[str, Any]:
    """返回带修正成交额与 trust 元数据的 market_stats。"""
    stats = dict(market_stats or {})
    resolved = resolve_total_amount_yi_for_bar_date(
        bar_date,
        market_stats=stats,
        fetched_at=fetched_at,
    )
    yi = resolved.get("total_amount_yi")
    if yi is not None:
        stats["total_amount"] = float(yi)
    stats["total_amount_source"] = resolved.get("source")
    stats["amount_trust"] = resolved.get("trust")
    if resolved.get("exchange"):
        stats["exchange_amount_breakdown"] = resolved["exchange"]
    spot = resolved.get("spot_amount_yi")
    if spot is not None and yi is not None and abs(spot - yi) > 1:
        stats["spot_total_amount_yi"] = spot
    return stats


def repair_market_snapshot_file(path) -> bool:
    """修正磁盘快照中的 total_amount（不可信时改用交易所口径）。"""
    from pathlib import Path
    import json

    p = Path(path)
    if not p.is_file():
        return False
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    bd = str(data.get("bar_date") or p.stem)[:10]
    stats = data.get("market_stats") or {}
    before = _safe_float(stats.get("total_amount"))
    patched = patch_market_stats_amount(bd, stats, str(data.get("fetched_at") or ""))
    after = _safe_float(patched.get("total_amount"))
    if after is None:
        return False
    if before is not None and abs(before - after) < 0.5:
        return False
    data["market_stats"] = patched
    data["amount_repaired_at"] = datetime.now(_CN_TZ).isoformat(timespec="seconds")
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    logger.info("[TurnoverHistory] 已修正 %s total_amount %.0f -> %.0f", bd, before or 0, after)
    return True


def repair_market_snapshots_in_dir(market_dir, *, bar_dates: Optional[List[str]] = None) -> int:
    from pathlib import Path

    root = Path(market_dir)
    fixed = 0
    paths = sorted(root.glob("2026-*.json"))
    for path in paths:
        bd = path.stem
        if bar_dates and bd not in bar_dates and bd.replace("-", "") not in bar_dates:
            continue
        if repair_market_snapshot_file(path):
            fixed += 1
    return fixed


def _pack_amount(
    bar_date: str,
    total_yi: float,
    source: str,
    trust: Dict[str, Any],
    exchange: Optional[Dict[str, Any]],
    spot_yi: Optional[float],
) -> Dict[str, Any]:
    return {
        "bar_date": bar_date,
        "total_amount_yi": round(total_yi, 2),
        "source": source,
        "trust": trust,
        "exchange": exchange,
        "spot_amount_yi": spot_yi,
    }


def _safe_float(val: Any) -> Optional[float]:
    if val is None:
        return None
    try:
        if isinstance(val, str):
            val = re.sub(r"[\s,，]", "", val)
        return float(val)
    except (TypeError, ValueError):
        return None
