# -*- coding: utf-8 -*-
"""用户持仓快照（来自券商截图识别或手工录入）。"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from data_provider.base import normalize_stock_code

logger = logging.getLogger(__name__)

DEFAULT_SNAPSHOT_PATH = Path("data/holdings_snapshot.json")


@dataclass
class HoldingPosition:
    """单只股票持仓（截图/录入）。"""

    code: str
    name: Optional[str] = None
    cost_price: Optional[float] = None
    current_price: Optional[float] = None
    daily_pnl_pct: Optional[float] = None
    daily_pnl_amount: Optional[float] = None
    quantity: Optional[int] = None
    market_value: Optional[float] = None
    confidence: str = "medium"

    def unrealized_pnl_pct(self) -> Optional[float]:
        if self.cost_price is None or self.current_price is None:
            return None
        if self.cost_price <= 0:
            return None
        return (self.current_price - self.cost_price) / self.cost_price * 100.0

    def to_context_dict(self) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "code": self.code,
            "name": self.name,
            "cost_price": self.cost_price,
            "current_price": self.current_price,
            "daily_pnl_pct": self.daily_pnl_pct,
            "daily_pnl_amount": self.daily_pnl_amount,
            "quantity": self.quantity,
            "market_value": self.market_value,
            "unrealized_pnl_pct": self.unrealized_pnl_pct(),
            "data_role": "broker_screenshot",
            "daily_pnl_note": "券商持仓页「当日盈亏」，为截屏时点口径，不等于行情收盘涨跌%",
        }
        return {k: v for k, v in payload.items() if v is not None}


@dataclass
class HoldingsSnapshot:
    """一批持仓快照。"""

    captured_at: str
    source: str = "image"
    positions: Dict[str, HoldingPosition] = field(default_factory=dict)

    def get(self, stock_code: str) -> Optional[HoldingPosition]:
        return self.positions.get(normalize_stock_code(stock_code))

    def codes(self) -> List[str]:
        return list(self.positions.keys())

    def to_dict(self) -> Dict[str, Any]:
        return {
            "captured_at": self.captured_at,
            "source": self.source,
            "positions": {code: asdict(pos) for code, pos in self.positions.items()},
        }


def _safe_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _safe_int(value: Any) -> Optional[int]:
    if value is None:
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def holding_from_dict(raw: Dict[str, Any]) -> Optional[HoldingPosition]:
    code = normalize_stock_code(str(raw.get("code") or ""))
    if not code:
        return None
    name = raw.get("name")
    if isinstance(name, str):
        name = name.strip() or None
    conf = str(raw.get("confidence") or "medium").lower()
    if conf not in {"high", "medium", "low"}:
        conf = "medium"
    return HoldingPosition(
        code=code,
        name=name,
        cost_price=_safe_float(raw.get("cost_price")),
        current_price=_safe_float(raw.get("current_price")),
        daily_pnl_pct=_safe_float(raw.get("daily_pnl_pct")),
        daily_pnl_amount=_safe_float(raw.get("daily_pnl_amount")),
        quantity=_safe_int(raw.get("quantity")),
        market_value=_safe_float(raw.get("market_value")),
        confidence=conf,
    )


def build_snapshot_from_positions(
    positions: List[HoldingPosition],
    *,
    source: str = "image",
    captured_at: Optional[datetime] = None,
) -> HoldingsSnapshot:
    captured = captured_at or datetime.now()
    by_code: Dict[str, HoldingPosition] = {}
    for pos in positions:
        if pos and pos.code:
            by_code[pos.code] = pos
    return HoldingsSnapshot(
        captured_at=captured.isoformat(timespec="seconds"),
        source=source,
        positions=by_code,
    )


def save_holdings_snapshot(
    snapshot: HoldingsSnapshot,
    path: Optional[Path] = None,
) -> Path:
    target = path or DEFAULT_SNAPSHOT_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(snapshot.to_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    logger.info("持仓快照已保存: %s (%s 只)", target, len(snapshot.positions))
    try:
        from src.config import get_config

        cfg = get_config()
        if getattr(cfg, "portfolio_holdings_auto_sync", True):
            from src.services.portfolio_holdings_sync import sync_holdings_snapshot_to_portfolio

            sync_result = sync_holdings_snapshot_to_portfolio(config=cfg)
            if sync_result.get("ok"):
                logger.info(
                    "[Portfolio] 持仓快照已自动同步: account_id=%s inserted=%s",
                    sync_result.get("account_id"),
                    (sync_result.get("trade_result") or {}).get("inserted_count"),
                )
    except Exception as exc:
        logger.warning("[Portfolio] 持仓快照自动同步失败（不影响快照保存）: %s", exc)
    return target


def load_holdings_snapshot(path: Optional[Path] = None) -> Optional[HoldingsSnapshot]:
    target = path or DEFAULT_SNAPSHOT_PATH
    if not target.is_file():
        return None
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("读取持仓快照失败 %s: %s", target, exc)
        return None
    if not isinstance(data, dict):
        return None
    positions_raw = data.get("positions") or {}
    positions: Dict[str, HoldingPosition] = {}
    if isinstance(positions_raw, dict):
        for _, item in positions_raw.items():
            if isinstance(item, dict):
                pos = holding_from_dict(item)
                if pos:
                    positions[pos.code] = pos
    elif isinstance(positions_raw, list):
        for item in positions_raw:
            if isinstance(item, dict):
                pos = holding_from_dict(item)
                if pos:
                    positions[pos.code] = pos
    if not positions:
        return None
    return HoldingsSnapshot(
        captured_at=str(data.get("captured_at") or ""),
        source=str(data.get("source") or "file"),
        positions=positions,
    )
