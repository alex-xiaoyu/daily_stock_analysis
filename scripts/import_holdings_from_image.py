#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从券商持仓截图导入成本/盈亏，并可选触发分析。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.services.holdings_image_extractor import extract_holdings_from_image
from src.services.holdings_snapshot import save_holdings_snapshot


def main() -> int:
    parser = argparse.ArgumentParser(description="Import holdings from broker screenshot")
    parser.add_argument("image", type=Path, help="持仓截图路径 (png/jpg)")
    parser.add_argument(
        "--run-analysis",
        action="store_true",
        help="导入后立即分析快照中的股票",
    )
    parser.add_argument("--no-notify", action="store_true", help="分析时不推送")
    args = parser.parse_args()

    path = args.image.expanduser().resolve()
    if not path.is_file():
        print(f"文件不存在: {path}", file=sys.stderr)
        return 1

    suffix = path.suffix.lower()
    mime = {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
        ".gif": "image/gif",
    }.get(suffix, "image/jpeg")

    data = path.read_bytes()
    snapshot, _raw = extract_holdings_from_image(data, mime)
    saved = save_holdings_snapshot(snapshot)
    codes = ",".join(snapshot.codes())
    print(f"已保存持仓快照: {saved}")
    print(f"共 {len(snapshot.codes())} 只: {codes}")
    for pos in snapshot.positions.values():
        up = pos.unrealized_pnl_pct()
        up_s = f"{up:+.2f}%" if up is not None else "N/A"
        day_s = f"{pos.daily_pnl_pct:+.2f}%" if pos.daily_pnl_pct is not None else "N/A"
        print(
            f"  {pos.code} {pos.name or ''} 成本={pos.cost_price} 现价={pos.current_price} "
            f"浮盈={up_s} 当日={day_s}"
        )

    if args.run_analysis:
        from main import main as run_main

        argv = ["main.py", "--stocks", codes, "--no-market-review", "--force-run"]
        if args.no_notify:
            argv.append("--no-notify")
        sys.argv = argv
        run_main()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
