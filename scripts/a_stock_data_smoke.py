#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""a-stock-data 全端点冒烟：依次调用 28+ 端点并写入 JSON 报告。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from data_provider.data_fetcher import AStockDataClient, is_a_stock_data_enabled


def main() -> int:
    parser = argparse.ArgumentParser(description="a-stock-data 全端点冒烟测试")
    parser.add_argument("--date", default="", help="交易日 YYYY-MM-DD")
    parser.add_argument("--code", default="600519", help="样本股票代码")
    parser.add_argument("--no-cache", action="store_true", help="跳过 JSON 缓存")
    parser.add_argument(
        "--out",
        default="",
        help="输出路径，默认 data/a_stock_data/smoke_{date}.json",
    )
    args = parser.parse_args()

    if not is_a_stock_data_enabled():
        print("A_STOCK_DATA_ENABLED=false，已跳过")
        return 0

    client = AStockDataClient(cache_enabled=not args.no_cache)
    report = client.fetch_all_endpoints(
        sample_code=args.code,
        bar_date=args.date or None,
        force_refresh=args.no_cache,
    )
    bd = report.get("trade_date", "unknown")
    out_path = Path(args.out) if args.out else ROOT / "data" / "a_stock_data" / f"smoke_{bd.replace('-', '')}.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"trade_date={bd} sample={report.get('sample_code')}")
    print(f"total={report.get('total')} ok={report.get('ok')} empty={report.get('empty')} error={report.get('error')} skipped={report.get('skipped')}")
    print(f"report -> {out_path}")

    for eid, row in sorted((report.get("endpoints") or {}).items()):
        st = row.get("status")
        mark = "✓" if st == "ok" else ("~" if st in ("empty", "fetch_failed") else ("-" if st == "skipped" else "✗"))
        print(f"  {mark} {eid:32s} {st:8s} {row.get('elapsed_s')}s")

    return 0 if int(report.get("error") or 0) == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
