#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
次日推荐回测：T 日 6 票 vs T+1 个股表现。

用法：
  python scripts/backtest_assistant_practice.py
  python scripts/backtest_assistant_practice.py --date 2026-05-29
  python scripts/backtest_assistant_practice.py --include-unvalidated
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[1]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))


def main() -> int:
    parser = argparse.ArgumentParser(description="小助手次日推荐回测（AP）")
    parser.add_argument(
        "--date",
        dest="signal_date",
        help="行情基准日 YYYY-MM-DD",
    )
    parser.add_argument(
        "--pending",
        action="store_true",
        help="仅处理 pending 或尚无结果的日期",
    )
    parser.add_argument(
        "--include-unvalidated",
        action="store_true",
        help="包含质检未通过的 practice 归档（默认跳过）",
    )
    args = parser.parse_args()

    from src.services.assistant_practice_backtest import (
        run_all_practice_backtests,
        run_assistant_practice_backtest,
    )

    require_ok = not args.include_unvalidated

    if args.signal_date:
        payload = run_assistant_practice_backtest(
            args.signal_date,
            require_validation_ok=require_ok,
        )
        print(f"signal={payload.get('signal_date')} eval={payload.get('eval_date')}")
        print(f"pending={payload.get('pending')}")
        if not payload.get("pending"):
            print(f"summary={payload.get('summary')}")
        return 0

    rows = run_all_practice_backtests(
        only_pending=args.pending,
        require_validation_ok=require_ok,
    )
    for row in rows:
        if row.get("skipped"):
            print(f"[SKIP] {row.get('signal_date')}: {row['skipped']}")
        elif row.get("error"):
            print(f"[ERR] {row.get('signal_date')}: {row['error']}")
        else:
            sm = row.get("summary") or {}
            print(
                f"{row.get('signal_date')} → {row.get('eval_date')} "
                f"pending={row.get('pending')} "
                f"close_wr={sm.get('close_win_rate')}"
            )
    print(f"done: {len(rows)} practice backtest(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
