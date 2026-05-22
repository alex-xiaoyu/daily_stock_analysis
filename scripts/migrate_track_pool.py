#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""一次性迁移 data/track_pool.json 至 CRM 扩展字段。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.services.stock_memory import load_track_pool, save_track_pool  # noqa: E402


def main() -> int:
    pool = load_track_pool(persist_migration=True)
    save_track_pool(pool)
    print(f"✅ track_pool 已迁移，共 {len(pool)} 条")
    for item in pool:
        print(
            f"  - {item.get('code')} {item.get('name')} | "
            f"reason={str(item.get('entry_reason', ''))[:40]}..."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
