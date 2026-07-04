# -*- coding: utf-8 -*-

from datetime import date, timedelta

from src.services.assistant_backtest_common import is_eval_pending
from src.services.assistant_practice_backtest import _agg_tickets


def test_is_eval_pending_future() -> None:
    future = date.today() + timedelta(days=30)
    pending, reason = is_eval_pending(future, latest_closed=date.today())
    assert pending
    assert "尚未收盘" in reason


def test_agg_tickets() -> None:
    tickets = [
        {"status": "ok", "close_win": True, "tradable": True, "discipline_win": True},
        {"status": "ok", "close_win": False, "tradable": False, "discipline_win": None},
    ]
    agg = _agg_tickets(tickets)
    assert agg["ok"] == 2
    assert agg["close_wins"] == 1
    assert agg["close_win_rate"] == 0.5
