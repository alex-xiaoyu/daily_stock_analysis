# -*- coding: utf-8 -*-
"""将 data/holdings_snapshot.json 同步为 Portfolio 成交与快照（免手工 CSV）。"""

from __future__ import annotations

import hashlib
import logging
from datetime import date
from typing import Any, Dict, List, Optional

from data_provider.base import canonical_stock_code
from src.config import Config, get_config
from src.services.holdings_snapshot import (
    HoldingPosition,
    HoldingsSnapshot,
    load_holdings_snapshot,
)
from src.services.portfolio_service import (
    PortfolioConflictError,
    PortfolioService,
)

logger = logging.getLogger(__name__)

CASH_SYNC_NOTE = "holdings_snapshot:initial_deposit"


def _parse_snapshot_date(snapshot: HoldingsSnapshot) -> date:
    raw = (snapshot.captured_at or "").strip()
    if len(raw) >= 10:
        try:
            return date.fromisoformat(raw[:10])
        except ValueError:
            pass
    return date.today()


def _find_or_create_account(
    service: PortfolioService,
    *,
    name: str,
    broker: str,
) -> Dict[str, Any]:
    broker_norm = (broker or "").strip().lower()
    name_norm = (name or "").strip()
    for row in service.list_accounts(include_inactive=False):
        row_broker = (row.get("broker") or "").strip().lower()
        if row.get("name") == name_norm and row_broker == broker_norm:
            return row
    return service.create_account(
        name=name_norm or "默认账户",
        broker=broker_norm or None,
        market="cn",
        base_currency="CNY",
    )


def _has_initial_cash_deposit(service: PortfolioService, account_id: int) -> bool:
    page = service.list_cash_ledger_events(
        account_id=account_id,
        page=1,
        page_size=100,
    )
    for item in page.get("items") or []:
        note = str(item.get("note") or "")
        if CASH_SYNC_NOTE in note:
            return True
    return False


def _build_holdings_trade_record(
    pos: HoldingPosition,
    *,
    trade_date: date,
) -> Optional[Dict[str, Any]]:
    symbol = canonical_stock_code(pos.code)
    qty = pos.quantity
    price = pos.cost_price
    if not symbol or qty is None or qty <= 0 or price is None or price <= 0:
        return None

    payload = f"holdings_sync|{trade_date.isoformat()}|{symbol}|buy|{qty:.4f}|{price:.6f}"
    dedup_hash = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return {
        "symbol": symbol,
        "trade_date": trade_date,
        "side": "buy",
        "quantity": float(qty),
        "price": float(price),
        "fee": 0.0,
        "tax": 0.0,
        "market": "cn",
        "currency": "CNY",
        "trade_uid": f"holdings_sync_{symbol}",
        "dedup_hash": dedup_hash,
        "note": f"holdings_snapshot:{pos.name or symbol}",
    }


def sync_holdings_snapshot_to_portfolio(
    *,
    account_id: Optional[int] = None,
    account_name: Optional[str] = None,
    broker: Optional[str] = None,
    as_of: Optional[date] = None,
    config: Optional[Config] = None,
) -> Dict[str, Any]:
    """
    读取持仓快照 → 创建/匹配账户 → 初始资金流入 → 买入成交 → 刷新 Portfolio 快照。

    可重复调用：已存在的 trade_uid / dedup_hash 会跳过。
    """
    cfg = config or get_config()
    snapshot = load_holdings_snapshot()
    if snapshot is None or not snapshot.positions:
        return {
            "ok": False,
            "message": "未找到 data/holdings_snapshot.json 或持仓为空",
            "account_id": None,
            "trade_result": None,
            "snapshot_refreshed": False,
        }

    service = PortfolioService()

    acct_name = account_name or getattr(cfg, "portfolio_holdings_account_name", "国信证券")
    acct_broker = broker or getattr(cfg, "portfolio_holdings_broker", "guosen")

    if account_id is not None:
        matches = [a for a in service.list_accounts(include_inactive=False) if a.get("id") == account_id]
        if not matches:
            return {
                "ok": False,
                "message": f"账户不存在: {account_id}",
                "account_id": account_id,
                "trade_result": None,
                "snapshot_refreshed": False,
            }
        account_dict = matches[0]
    else:
        account_dict = _find_or_create_account(
            service,
            name=acct_name,
            broker=acct_broker,
        )

    aid = int(account_dict["id"])
    trade_date = as_of or _parse_snapshot_date(snapshot)

    positions: List[HoldingPosition] = list(snapshot.positions.values())
    records: List[Dict[str, Any]] = []
    total_cost = 0.0
    for pos in positions:
        rec = _build_holdings_trade_record(pos, trade_date=trade_date)
        if rec is None:
            continue
        records.append(rec)
        total_cost += float(rec["quantity"]) * float(rec["price"])

    if not records:
        return {
            "ok": False,
            "message": "持仓快照中没有可导入的有效数量/成本价",
            "account_id": aid,
            "trade_result": None,
            "snapshot_refreshed": False,
        }

    cash_inserted = False
    if total_cost > 0 and not _has_initial_cash_deposit(service, aid):
        try:
            service.record_cash_ledger(
                account_id=aid,
                event_date=trade_date,
                direction="in",
                amount=round(total_cost * 1.02, 2),
                currency="CNY",
                note=f"{CASH_SYNC_NOTE} 覆盖买入成本约 {total_cost:.2f}",
            )
            cash_inserted = True
        except Exception as exc:
            logger.warning("[PortfolioSync] 初始资金录入失败: %s", exc)

    inserted_count = 0
    duplicate_count = 0
    failed_count = 0
    errors: List[str] = []
    for rec in records:
        try:
            service.record_trade(
                account_id=aid,
                symbol=str(rec["symbol"]),
                trade_date=rec["trade_date"],
                side="buy",
                quantity=float(rec["quantity"]),
                price=float(rec["price"]),
                fee=0.0,
                tax=0.0,
                market="cn",
                currency="CNY",
                trade_uid=str(rec.get("trade_uid") or ""),
                dedup_hash=str(rec.get("dedup_hash") or ""),
                note=str(rec.get("note") or ""),
            )
            inserted_count += 1
        except PortfolioConflictError:
            duplicate_count += 1
        except Exception as exc:
            failed_count += 1
            errors.append(f"{rec.get('symbol')}: {exc}")

    trade_result = {
        "inserted_count": inserted_count,
        "duplicate_count": duplicate_count,
        "failed_count": failed_count,
        "errors": errors[:20],
    }

    snapshot_refreshed = False
    try:
        service.get_portfolio_snapshot(account_id=aid, as_of=trade_date, cost_method="fifo")
        snapshot_refreshed = True
    except Exception as exc:
        logger.warning("[PortfolioSync] 刷新快照失败: %s", exc)

    ok = (trade_result.get("inserted_count") or 0) > 0 or (trade_result.get("duplicate_count") or 0) > 0

    return {
        "ok": ok,
        "message": (
            f"已同步 {trade_result.get('inserted_count', 0)} 笔买入，"
            f"跳过重复 {trade_result.get('duplicate_count', 0)} 笔"
        ),
        "account_id": aid,
        "account_name": account_dict.get("name"),
        "trade_date": trade_date.isoformat(),
        "position_count": len(records),
        "total_cost": round(total_cost, 2),
        "cash_deposit_added": cash_inserted,
        "trade_result": trade_result,
        "snapshot_refreshed": snapshot_refreshed,
    }
