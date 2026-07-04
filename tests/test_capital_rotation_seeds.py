# -*- coding: utf-8 -*-

from src.services.market_analysis_digest import build_capital_rotation_seeds


def test_capital_rotation_seeds_huatian_power_example() -> None:
    seeds = build_capital_rotation_seeds(
        sector_top5=[{"name": "电力、热力生产和供应业", "change_pct": 3.14}],
        sector_bottom5=[{"name": "软件和信息技术服务业", "change_pct": -5.52}],
        capital_flows={
            "sector_fund_flow_rank": {
                "status": "ok",
                "inflow_top": [{"name": "电力", "main_net_yi": 12.3}],
                "inflow_bottom": [{"name": "半导体", "main_net_yi": -8.1}],
            }
        },
        hot_stocks=[
            {"name": "华天科技", "change_pct": -10.0},
            {"name": "大唐发电", "change_pct": 7.88},
        ],
        board_ladder={"industry_limit_concentration": [{"name": "电力", "limit_up_count": 5}]},
    )
    blob = "\n".join(seeds)
    assert "跷跷板" in blob or "抽血" in blob
    assert "华天科技" in blob
    assert "电力" in blob


def test_capital_rotation_seeds_fallback_when_no_flow_rank() -> None:
    seeds = build_capital_rotation_seeds(
        sector_top5=[{"name": "A", "change_pct": 2.0}],
        sector_bottom5=[{"name": "B", "change_pct": -3.0}],
        capital_flows={"sector_fund_flow_rank": {"status": "fetch_failed"}},
        hot_stocks=[],
        board_ladder=None,
    )
    assert any("跷跷板" in s or "缺失" in s for s in seeds)
