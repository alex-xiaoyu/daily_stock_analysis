# -*- coding: utf-8 -*-
"""
AKShare 桥接：筹码、个股主力净流入、日线等，供短线缓存/评分 fallback。

优先使用已安装的 akshare；未安装时尝试 third_party/akshare。
失败 fail-open，不抛到主流程。
"""

from __future__ import annotations

import logging
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional

import pandas as pd

from data_provider.base import is_bse_code, normalize_stock_code
from data_provider.realtime_types import ChipDistribution, safe_float

logger = logging.getLogger(__name__)

_AK_MODULE: Any = None
_AK_IMPORT_TRIED = False
_AK_AVAILABLE = False


def is_akshare_bridge_enabled() -> bool:
    return os.getenv("AKSHARE_BRIDGE_ENABLED", "true").lower() != "false"


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _vendor_akshare_path() -> Path:
    return _repo_root() / "third_party" / "akshare"


def get_akshare_module() -> Any:
    """导入 akshare（pip 优先，其次 vendor）。"""
    global _AK_MODULE, _AK_IMPORT_TRIED, _AK_AVAILABLE
    if _AK_IMPORT_TRIED:
        if not _AK_AVAILABLE:
            raise RuntimeError("akshare 不可用")
        return _AK_MODULE
    _AK_IMPORT_TRIED = True
    try:
        import akshare as ak_mod

        _AK_MODULE = ak_mod
        _AK_AVAILABLE = True
        return _AK_MODULE
    except ImportError:
        pass
    vendor = _vendor_akshare_path()
    if vendor.is_dir():
        vendor_str = str(vendor)
        if vendor_str not in sys.path:
            sys.path.insert(0, vendor_str)
        try:
            import akshare as ak_mod

            _AK_MODULE = ak_mod
            _AK_AVAILABLE = True
            logger.info("[akshare_bridge] 使用 vendor: %s", vendor)
            return _AK_MODULE
        except Exception as exc:
            logger.debug("[akshare_bridge] vendor 导入失败: %s", exc)
    _AK_AVAILABLE = False
    raise RuntimeError("akshare 不可用（未安装且 vendor 不可用）")


def is_akshare_bridge_available() -> bool:
    if not is_akshare_bridge_enabled():
        return False
    try:
        get_akshare_module()
        return True
    except Exception:
        return False


def a_share_market(code: str) -> str:
    """东财个股接口 market 参数：sh / sz / bj。"""
    c = normalize_stock_code(code)
    if is_bse_code(c):
        return "bj"
    if c.startswith(("6", "5", "9")):
        return "sh"
    return "sz"


def _retry_call(label: str, fn, *, attempts: int = 3, base_sleep: float = 1.0):
    last_exc: Optional[Exception] = None
    for attempt in range(1, attempts + 1):
        try:
            return fn()
        except Exception as exc:
            last_exc = exc
            if attempt < attempts:
                sleep_s = base_sleep * attempt
                logger.info(
                    "[akshare_bridge] %s 第 %s 次失败，%.1fs 后重试: %s",
                    label,
                    attempt,
                    sleep_s,
                    exc,
                )
                time.sleep(sleep_s)
    if last_exc is not None:
        raise last_exc
    return None


def fetch_chip_distribution(code: str) -> Optional[ChipDistribution]:
    """东财筹码 stock_cyq_em → ChipDistribution（需 MiniRacer）。"""
    if not is_akshare_bridge_enabled():
        return None
    c = normalize_stock_code(code)
    if not c or len(c) != 6:
        return None
    from data_provider.miniracer_probe import is_miniracer_usable

    if not is_miniracer_usable():
        logger.debug("[akshare_bridge] %s 跳过筹码：MiniRacer 不可用", c)
        return None
    try:
        ak = get_akshare_module()

        def _call():
            return ak.stock_cyq_em(symbol=c)

        df = _retry_call(f"stock_cyq_em({c})", _call)
        if df is None or df.empty:
            return None
        latest = df.iloc[-1]
        return ChipDistribution(
            code=c,
            date=str(latest.get("日期", "")),
            profit_ratio=safe_float(latest.get("获利比例")),
            avg_cost=safe_float(latest.get("平均成本")),
            cost_90_low=safe_float(latest.get("90成本-低")),
            cost_90_high=safe_float(latest.get("90成本-高")),
            concentration_90=safe_float(latest.get("90集中度")),
            cost_70_low=safe_float(latest.get("70成本-低")),
            cost_70_high=safe_float(latest.get("70成本-高")),
            concentration_70=safe_float(latest.get("70集中度")),
            source="akshare_bridge_cyq",
        )
    except Exception as exc:
        logger.debug("[akshare_bridge] chip %s: %s", c, exc)
        return None


def chip_distribution_to_dict(chip: ChipDistribution) -> Dict[str, Any]:
    return {
        "code": chip.code,
        "date": chip.date,
        "source": chip.source or "akshare_bridge_cyq",
        "profit_ratio": chip.profit_ratio,
        "avg_cost": chip.avg_cost,
        "cost_90_low": chip.cost_90_low,
        "cost_90_high": chip.cost_90_high,
        "concentration_90": chip.concentration_90,
        "cost_70_low": chip.cost_70_low,
        "cost_70_high": chip.cost_70_high,
        "concentration_70": chip.concentration_70,
    }


def fetch_chip_dict(code: str) -> Dict[str, Any]:
    chip = fetch_chip_distribution(code)
    if chip is None:
        return {"error": f"No chip distribution data available for {normalize_stock_code(code)}"}
    return chip_distribution_to_dict(chip)


def fetch_fund_flow_snapshot_fields(code: str) -> Dict[str, Any]:
    """
    东财个股日度资金流 → 与 skill zjlx 兼容的 fund_flow 字段（落盘用）。
    """
    if not is_akshare_bridge_enabled():
        return {}
    c = normalize_stock_code(code)
    if not c or len(c) != 6:
        return {}
    market = a_share_market(c)
    try:
        ak = get_akshare_module()

        def _call():
            return ak.stock_individual_fund_flow(stock=c, market=market)

        df = _retry_call(f"stock_individual_fund_flow({c})", _call)
        if df is None or df.empty:
            return {}
        latest = df.iloc[-1]
        ratio = latest.get("主力净流入-净占比")
        if ratio is None or (isinstance(ratio, float) and pd.isna(ratio)):
            return {}
        ratio_f = float(ratio)
        net = latest.get("主力净流入-净额")
        net_f = float(net) if net is not None and not pd.isna(net) else None
        return {
            "main_net_ratio_pct": ratio_f,
            "main_flow_text": f"主力净比{ratio_f:+.2f}%",
            "main_net_inflow": net_f,
            "source": "akshare_bridge_fund_flow",
            "trade_date": str(latest.get("日期", "")),
        }
    except Exception as exc:
        logger.debug("[akshare_bridge] fund_flow %s: %s", c, exc)
        return {}


def fetch_fund_flow_for_short_term_scoring(code: str) -> Optional[Dict[str, Any]]:
    """评分用资金流 dict（与 short_term_scoring 一致）。"""
    fields = fetch_fund_flow_snapshot_fields(code)
    if fields.get("main_net_ratio_pct") is None:
        return None
    return {
        "status": "ok",
        "source": fields.get("source") or "akshare_bridge_fund_flow",
        "main_net_ratio_pct": fields["main_net_ratio_pct"],
        "main_flow_text": fields.get("main_flow_text"),
        "main_net_inflow": fields.get("main_net_inflow"),
    }
