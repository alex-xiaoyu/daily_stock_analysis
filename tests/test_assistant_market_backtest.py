# -*- coding: utf-8 -*-

from src.services.assistant_market_backtest import (
    classify_eval_scenario,
    parse_inflow_sectors,
    parse_scenarios_from_market_md,
)


def test_parse_scenarios_from_market_md() -> None:
    md = """
### 四、情绪阶段与明日情景预测
| 情景 | 概率 | 触发 |
| **A – 继续退潮** | 55% | x |
| **B – 短线反弹** | 30% | y |
| **C – 结构性分化** | 15% | z |
"""
    rows = parse_scenarios_from_market_md(md)
    assert len(rows) == 3
    assert rows[0]["key"] == "A"
    assert rows[0]["probability_pct"] == 55


def test_parse_inflow_sectors() -> None:
    text = "流入端：电力、热力生产供应业累计涨幅约 +3.1%"
    names = parse_inflow_sectors(text)
    assert "电力" in names


def test_classify_eval_scenario_retreat() -> None:
    facts = {
        "indices": [{"code": "000001", "change_pct": -0.8}],
        "market_stats": {"up_count": 1500, "down_count": 3800},
        "limit_pool_summary": {"broken_rate": 0.52},
        "capital_flows": {"market_main_force": {"net_amount_yi": -1200}},
    }
    assert classify_eval_scenario(facts) == "A"
