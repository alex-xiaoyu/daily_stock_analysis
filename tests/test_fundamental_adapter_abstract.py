# -*- coding: utf-8 -*-

import pandas as pd

from data_provider.fundamental_adapter import _parse_financial_abstract


def test_parse_financial_abstract_pivot_table() -> None:
    df = pd.DataFrame(
        [
            {"选项": "常用指标", "指标": "归母净利润", "20251231": 100.0, "20241231": 80.0},
            {"选项": "常用指标", "指标": "营业总收入", "20251231": 1000.0, "20241231": 900.0},
            {"选项": "常用指标", "指标": "净资产收益率", "20251231": 12.5, "20241231": 11.0},
        ]
    )
    payload = _parse_financial_abstract(df)
    growth = payload["growth"]
    assert growth["net_profit_yoy"] == 25.0
    assert growth["revenue_yoy"] is not None
    assert growth["roe"] == 12.5
    assert payload["financial_report"]["report_date"] == "2025-12-31"
