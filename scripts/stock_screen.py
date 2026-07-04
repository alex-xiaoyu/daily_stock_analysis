#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""规则选股：全市场 spot + a-stock 补数 → 11 条硬规则 → reports/stock_screen_{date}.md"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.services.stock_screen import (
    build_stock_screen_markdown,
    config_from_env,
    run_stock_screen,
    save_stock_screen_artifacts,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-7s | %(message)s",
    datefmt="%H:%M:%S",
)


def main() -> int:
    parser = argparse.ArgumentParser(description="规则选股（无 LLM）")
    parser.add_argument(
        "--bar-date",
        default="",
        help="交易日 YYYY-MM-DD；默认取当前有效交易日",
    )
    parser.add_argument(
        "--max-enrich",
        type=int,
        default=0,
        help="深度补数上限（覆盖 STOCK_SCREEN_MAX_ENRICH）",
    )
    parser.add_argument(
        "--float-mcap-max-yi",
        type=float,
        default=0,
        help="流通市值上限（亿元，覆盖 STOCK_SCREEN_FLOAT_MCAP_MAX_YI）",
    )
    parser.add_argument(
        "--refresh-spot",
        action="store_true",
        help="跑前刷新当日全市场 spot（收盘后建议开启）",
    )
    args = parser.parse_args()

    if args.bar_date:
        bar_date = args.bar_date.strip()[:10]
    else:
        from src.core.trading_calendar import get_effective_trading_date

        bar_date = get_effective_trading_date("cn").strftime("%Y-%m-%d")

    cfg = config_from_env(bar_date)
    if args.max_enrich > 0:
        cfg.max_enrich = args.max_enrich
    if args.float_mcap_max_yi > 0:
        cfg.float_mcap_max_yi = args.float_mcap_max_yi

    if args.refresh_spot:
        from src.services.short_term_market_cache import refresh_spot_market_only

        logging.info("刷新 %s 全市场 spot …", bar_date)
        refresh_spot_market_only(bar_date)

    try:
        payload = run_stock_screen(cfg)
    except FileNotFoundError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    md = build_stock_screen_markdown(payload, top_n=cfg.report_top_n)
    json_path, report_path = save_stock_screen_artifacts(payload, md)

    stats = payload.get("stats") or {}
    print(f"bar_date={bar_date} passed={stats.get('passed')} / enriched={stats.get('enriched')}")
    print(f"json -> {json_path}")
    print(f"report -> {report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
