#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
极致大盘分析回测：T 日预测 vs T+1 实际。

用法：
  python scripts/backtest_assistant_market.py
  python scripts/backtest_assistant_market.py --date 2026-05-29
  python scripts/backtest_assistant_market.py --pending   # 仅刷新未收盘项
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[1]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))


def main() -> int:
    parser = argparse.ArgumentParser(description="小助手极致大盘回测（AM）")
    parser.add_argument(
        "--date",
        dest="signal_date",
        help="行情基准日 YYYY-MM-DD；省略则处理全部 assistant_market_*.md",
    )
    parser.add_argument(
        "--pending",
        action="store_true",
        help="仅处理仍为 pending 或尚无回测结果的日期",
    )
    args = parser.parse_args()

    from src.services.assistant_market_backtest import (
        run_all_market_backtests,
        run_assistant_market_backtest,
    )

    if args.signal_date:
        payload = run_assistant_market_backtest(args.signal_date)
        print(f"signal={payload.get('signal_date')} eval={payload.get('eval_date')}")
        print(f"pending={payload.get('pending')}")
        if not payload.get("pending"):
            print(f"scores={payload.get('scores')}")
        return 0

    rows = run_all_market_backtests(only_pending=args.pending)
    for row in rows:
        if row.get("error"):
            print(f"[ERR] {row.get('signal_date')}: {row['error']}")
        else:
            print(
                f"{row.get('signal_date')} → {row.get('eval_date')} "
                f"pending={row.get('pending')} "
                f"scenario_hit={(row.get('scores') or {}).get('scenario_hit')}"
            )
    print(f"done: {len(rows)} market backtest(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
