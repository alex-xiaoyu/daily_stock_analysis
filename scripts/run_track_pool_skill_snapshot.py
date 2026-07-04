#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""对 track_pool.json 逐只调用 vendored stock-analyzer-skill fetch_stock.py，输出汇总 JSON。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[1]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

from data_provider.eastmoney_skill_bridge import (
    fetch_fund_flow_via_browser,
    fetch_stock_snapshot,
    is_eastmoney_skill_browser_enabled,
)


def main() -> int:
    pool_path = _REPO / "data" / "track_pool.json"
    rows = json.loads(pool_path.read_text(encoding="utf-8"))
    out: dict = {"pool_file": str(pool_path), "stocks": []}

    for item in rows:
        code = str(item.get("code") or "").strip()
        name = str(item.get("name") or "")
        if not code:
            continue
        snap = fetch_stock_snapshot(code)
        entry = {
            "code": code,
            "name": name,
            "status": item.get("status"),
            "quote": snap,
        }
        if is_eastmoney_skill_browser_enabled():
            entry["fund_flow"] = fetch_fund_flow_via_browser(code)
        out["stocks"].append(entry)
        ok = snap.get("success")
        print(f"{code} {name}: quote={'OK' if ok else 'FAIL'} {snap.get('error','')}")

    report_dir = _REPO / "reports"
    report_dir.mkdir(parents=True, exist_ok=True)
    out_path = report_dir / "track_pool_skill_snapshot.json"
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nWrote {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
