# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import sys
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.services.track_pool_analysis_gaps import list_track_pool_analysis_gaps


def test_list_gaps_marks_missing_when_no_history() -> None:
    pool = [
        {"code": "600519", "name": "茅台", "status": "holding"},
        {"code": "002929", "name": "润建", "status": "holding"},
    ]

    def fake_has(code: str, *, stale_days: int) -> bool:
        return code == "600519"

    with patch(
        "src.services.track_pool_analysis_gaps.load_track_pool",
        return_value=pool,
    ), patch(
        "src.services.track_pool_analysis_gaps._has_analysis_record",
        side_effect=fake_has,
    ):
        out = list_track_pool_analysis_gaps(stale_days=30)

    assert out["missing_count"] == 1
    assert out["missing_codes"] == ["002929"]
    assert out["covered_count"] == 1
