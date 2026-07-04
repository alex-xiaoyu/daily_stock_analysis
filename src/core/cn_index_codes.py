# -*- coding: utf-8 -*-
"""A 股指数代码解析（避免 000001 上证指数 vs 平安银行混淆）。"""

from __future__ import annotations

from typing import List, Optional, Tuple

# 六位数字 -> (行情拉取 legacy code, 中文名)
_INDEX_NAME_ALIASES: dict[str, str] = {
    "上证指数": "000001",
    "上证综指": "000001",
    "沪指": "000001",
    "深证成指": "399001",
    "深成指": "399001",
    "创业板指": "399006",
    "创业板": "399006",
    "科创50": "000688",
    "北证50": "899050",
}

CN_INDEX_SPECS: dict[str, Tuple[str, str]] = {
    "000001": ("sh000001", "上证指数"),
    "399001": ("sz399001", "深证成指"),
    "399006": ("sz399006", "创业板指"),
    "000688": ("sh000688", "科创50"),
    "899050": ("bj899050", "北证50"),
}

_INDEX_MIN_CLOSE = 400.0  # 低于该收盘价的「指数」缓存视为个股污染


def _digits(code: str) -> str:
    d = "".join(ch for ch in str(code or "") if ch.isdigit())
    return d[-6:].zfill(6) if d else ""


def classify_instrument(code: str) -> str:
    """返回 ``index`` | ``stock`` | ``unknown``。"""
    raw = (code or "").strip()
    if not raw:
        return "unknown"
    if raw in _INDEX_NAME_ALIASES:
        return "index"
    upper = raw.upper()
    lower = raw.lower()
    if upper.endswith(".SH") or upper.endswith(".SZ") or upper.endswith(".BJ"):
        base = _digits(raw)
        if upper.endswith(".SH") and base in CN_INDEX_SPECS:
            return "index"
        if upper.endswith(".SZ") or upper.endswith(".BJ"):
            return "stock"
    if lower.startswith(("sh", "sz", "bj")) and len(lower) > 2:
        base = _digits(raw)
        if base in CN_INDEX_SPECS:
            return "index"
    return "stock"


def resolve_index_fetch_code(code: str) -> Optional[str]:
    """解析为指数行情/历史用的 legacy code（如 sh000001）。"""
    raw = (code or "").strip()
    if not raw:
        return None
    if raw in _INDEX_NAME_ALIASES:
        dig = _INDEX_NAME_ALIASES[raw]
        return CN_INDEX_SPECS[dig][0]
    if classify_instrument(raw) != "index":
        return None
    lower = raw.lower()
    if lower.startswith(("sh", "sz", "bj")):
        return lower
    dig = _digits(raw)
    spec = CN_INDEX_SPECS.get(dig)
    return spec[0] if spec else None


def history_lookup_candidates(code: str) -> Tuple[List[str], str, str]:
    """
    历史 K 线库查询候选（勿把 sh000001 与 000001 个股混为同一 key）。

    Returns:
        candidates, canonical_write_code, instrument_type
    """
    raw = (code or "").strip()
    if classify_instrument(raw) == "index":
        legacy = resolve_index_fetch_code(raw) or raw.lower()
        dig = _digits(legacy)
        cands: List[str] = []
        for c in (legacy, f"{dig}.SH", f"{dig}.SZ", dig):
            if c and c not in cands:
                cands.append(c)
        return cands, legacy, "index"
    from data_provider.base import canonical_stock_code, normalize_stock_code

    normalized = canonical_stock_code(normalize_stock_code(raw))
    cands = []
    for c in (canonical_stock_code(raw), normalized):
        if c and c not in cands:
            cands.append(c)
    return cands, normalized, "stock"


def is_plausible_index_close(close: float) -> bool:
    try:
        return float(close) >= _INDEX_MIN_CLOSE
    except (TypeError, ValueError):
        return False
