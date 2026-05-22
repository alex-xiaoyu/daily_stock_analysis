# -*- coding: utf-8 -*-

from src.services.holdings_snapshot import HoldingPosition, build_snapshot_from_positions
from src.services.holdings_image_extractor import _parse_holdings_from_text


def test_parse_holdings_from_text() -> None:
    raw = """[
      {"code":"300442","name":"润泽科技","cost_price":108.725,"current_price":91.58,
       "daily_pnl_pct":-5.303,"quantity":200,"confidence":"high"}
    ]"""
    items = _parse_holdings_from_text(raw)
    assert len(items) == 1
    assert items[0].code == "300442"
    assert items[0].cost_price == 108.725
    assert abs((items[0].unrealized_pnl_pct() or 0) - (-15.77)) < 0.5


def test_holding_unrealized_pnl() -> None:
    pos = HoldingPosition(code="601016", cost_price=4.643, current_price=4.5)
    assert pos.unrealized_pnl_pct() is not None
    assert pos.unrealized_pnl_pct() < 0
