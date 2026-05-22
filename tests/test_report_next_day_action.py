# -*- coding: utf-8 -*-
"""Tests for next_day_action extraction."""

import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.utils.data_processing import extract_next_day_action


class TestExtractNextDayAction(unittest.TestCase):
    def test_reads_from_dashboard_core_conclusion(self):
        raw = {
            "dashboard": {
                "core_conclusion": {
                    "position_advice": {
                        "has_position": "继续持有",
                        "next_day_action": "反弹至压力减仓一半",
                    }
                }
            }
        }
        self.assertEqual(extract_next_day_action(raw), "反弹至压力减仓一半")

    def test_returns_none_when_missing(self):
        self.assertIsNone(extract_next_day_action({}))
        self.assertIsNone(extract_next_day_action(None))


if __name__ == "__main__":
    unittest.main()
