# -*- coding: utf-8 -*-

from src.core.market_review_prompt_cn import (
    CN_REQUIRED_SECTION_HEADINGS,
    build_cn_market_review_prompt,
    format_cn_core_indices_table,
)
from src.market_analyzer import MarketIndex


def test_cn_prompt_contains_required_sections() -> None:
    prompt = build_cn_market_review_prompt(
        date="2026-05-29",
        market_scope="A股市场",
        indices_table="| 指数 | 点位 |",
        stats_block="## 市场概况\n- 上涨: 1",
        sector_block="## 板块\n- 电力",
        news_block="## 市场新闻\n- 无",
        enrichment_block="## 增强数据\n- 高潮",
        strategy_block="## 策略\n- 防守",
    )
    for heading in CN_REQUIRED_SECTION_HEADINGS:
        assert heading in prompt
    assert "板块与个股深度逻辑" in prompt or "板块与个股" in prompt
    assert "数据 → 逻辑 → 策略" in prompt or "数据→逻辑→策略" in prompt
    assert "抖音" in prompt
    assert "北证50" in prompt
    assert len(CN_REQUIRED_SECTION_HEADINGS) == 9


def test_format_core_indices_table() -> None:
    table = format_cn_core_indices_table(
        [
            MarketIndex(code="000001", name="上证指数", current=3000, change_pct=0.5),
        ]
    )
    assert "上证指数" in table
    assert "3000.00" in table
    assert "北证50" in table
