#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""小助手 AM + AP 回测一键跑（未收盘写 pending）。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[1]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--date", dest="signal_date", help="仅指定信号日")
    parser.add_argument("--pending", action="store_true")
    parser.add_argument("--include-unvalidated", action="store_true")
    args = parser.parse_args()

    from src.services.assistant_market_backtest import (
        run_all_market_backtests,
        run_assistant_market_backtest,
    )
    from src.services.assistant_practice_backtest import (
        run_all_practice_backtests,
        run_assistant_practice_backtest,
    )

    if args.signal_date:
        run_assistant_market_backtest(args.signal_date)
        try:
            run_assistant_practice_backtest(
                args.signal_date,
                require_validation_ok=not args.include_unvalidated,
            )
        except ValueError as exc:
            print(f"practice skipped: {exc}")
        return 0

    run_all_market_backtests(only_pending=args.pending)
    run_all_practice_backtests(
        only_pending=args.pending,
        require_validation_ok=not args.include_unvalidated,
    )
    print("AM + AP backtests done")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
