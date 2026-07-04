# -*- coding: utf-8 -*-

from types import SimpleNamespace

from src.services.daily_picks_llm import (
    build_cross_check_payload,
    collect_data_gaps,
    is_daily_picks_llm_enabled,
    run_daily_picks_llm_cross_check,
)
from src.services.daily_picks_regime import MarketRegime


def test_is_daily_picks_llm_enabled_default():
    cfg = SimpleNamespace(daily_picks_llm_enabled=True, daily_picks_llm_review=False)
    assert is_daily_picks_llm_enabled(cfg) is True


def test_collect_data_gaps_turnover_missing():
    ctx = SimpleNamespace(
        spot_source="新浪",
        spot_has_turnover=False,
        market_note="震荡",
        regime=MarketRegime.CONSOLIDATION,
        runtime=SimpleNamespace(require_sector=False, require_fund_flow=False),
        strong_sector_names=set(),
        fail_open=False,
    )
    gaps = collect_data_gaps(ctx)
    keys = {g["key"] for g in gaps}
    assert "turnover" in keys
    assert "spot" in keys


def test_run_cross_check_without_llm_returns_fallback():
    pick = SimpleNamespace(
        code="600519",
        name="茅台",
        signal_score=70,
        composite_score=75.0,
        buy_signal="买入",
        trend_status="多头排列",
        bias_ma5=1.2,
        volume_ratio_5d=1.1,
        today_change_pct=0.5,
        turnover_rate=1.0,
        amount_yi=10.0,
        inflow_5d=1e8,
        signal_reasons=["多头"],
        risk_factors=[],
        entry_hint="回踩",
        stop_hint="止损",
        is_new_pick=False,
    )
    ctx = SimpleNamespace(
        spot_source="东财",
        spot_has_turnover=True,
        market_note="ok",
        regime=MarketRegime.STRONG,
        runtime=SimpleNamespace(
            mode="balanced",
            require_sector=False,
            require_fund_flow=False,
        ),
        strong_sector_names={"白酒"},
        fail_open=False,
        filters_enabled=[],
    )
    ctx.summary_line = lambda: "summary"

    class _NoLlm:
        def is_available(self):
            return False

    cfg = SimpleNamespace(
        daily_picks_llm_enabled=True,
        daily_picks_llm_review=False,
        daily_picks_llm_max_winrate=10,
        daily_picks_llm_max_momentum=8,
        daily_picks_llm_max_tokens=1200,
        daily_picks_llm_temperature=0.3,
    )
    result = run_daily_picks_llm_cross_check(
        winrate_picks=[pick],
        momentum_picks=[],
        filter_ctx=ctx,
        analyzer=_NoLlm(),
        config=cfg,
    )
    assert result.used_llm is False
    assert "模型交叉复核" in result.markdown
    assert "未配置" in result.markdown or "不可用" in result.markdown


def test_build_payload_includes_candidates():
    pick = SimpleNamespace(
        code="600519",
        name="茅台",
        signal_score=70,
        composite_score=75.0,
        buy_signal="买入",
        trend_status="多头排列",
        bias_ma5=1.2,
        volume_ratio_5d=1.1,
        today_change_pct=0.5,
        turnover_rate=1.0,
        amount_yi=10.0,
        inflow_5d=1e8,
        signal_reasons=["多头"],
        risk_factors=[],
        entry_hint="",
        stop_hint="",
        is_new_pick=False,
    )
    ctx = SimpleNamespace(
        spot_source="东财",
        spot_has_turnover=True,
        market_note="",
        regime=MarketRegime.CONSOLIDATION,
        runtime=SimpleNamespace(mode="balanced", require_sector=False, require_fund_flow=False),
        strong_sector_names=set(),
        fail_open=False,
        filters_enabled=[],
    )
    ctx.summary_line = lambda: "line"
    payload = build_cross_check_payload(
        winrate_picks=[pick],
        momentum_picks=[],
        filter_ctx=ctx,
        date_str="2026-05-23",
    )
    assert len(payload["winrate_candidates"]) == 1
    assert payload["winrate_candidates"][0]["code"] == "600519"
    assert "data_gaps" in payload
