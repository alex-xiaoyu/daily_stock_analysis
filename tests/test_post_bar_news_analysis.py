# -*- coding: utf-8 -*-
"""休市快讯分组筛选。"""

from src.services.post_bar_news_analysis import (
    analyze_post_bar_news,
    classify_news_sentiment,
    extract_sectors_from_market_text,
    format_analyzed_news_for_prompt,
)
from src.services.ths_news_enrich import enrich_items_batch


def test_extract_sectors_from_market_table() -> None:
    text = """
| 1 | **航空机场** | +1.38% |
| 5 | **公用事业** | +1.66% |
流入端：电力、热力生产供应业累计涨幅
"""
    sectors = extract_sectors_from_market_text(text)
    assert "航空机场" in sectors
    assert "公用事业" in sectors
    assert "电力" in sectors


def test_classify_bearish_power_cost() -> None:
    sent = classify_news_sentiment(
        "国际油价大涨 火电企业成本承压",
        sector="电力",
    )
    assert sent == "bearish"


def test_classify_bullish_oil_sector() -> None:
    sent = classify_news_sentiment(
        "国际油价大涨",
        sector="油气",
    )
    assert sent == "bullish"


def test_analyze_groups_and_filters_noise() -> None:
    items = enrich_items_batch(
        [
            {
                "title": "哥伦比亚总统选举开始投票",
                "digest": "",
                "published_at": "2026-05-31 21:00:00",
            },
            {
                "title": "电力企业受监管约谈 部分机组限产",
                "digest": "利空",
                "published_at": "2026-05-31 16:00:00",
            },
            {
                "title": "航空客流回暖 多家航司预增",
                "digest": "利好",
                "published_at": "2026-05-31 15:00:00",
            },
        ]
    )
    analysis = analyze_post_bar_news(items, ["电力", "航空机场"])
    assert analysis["total_input"] == 3
    sectors = {b["sector"] for b in analysis["sector_blocks"]}
    assert "哥伦比亚" not in sectors
    assert "电力" in sectors or "航空机场" in sectors


def test_format_analyzed_prompt_has_verdict() -> None:
    overlay = {
        "bar_date": "2026-05-29",
        "as_of": "2026-05-31 22:00:00",
        "count": 100,
    }
    analysis = {
        "total_input": 100,
        "relevant_count": 2,
        "sector_blocks": [
            {
                "sector": "电力",
                "bullish_count": 0,
                "bearish_count": 2,
                "neutral_count": 0,
                "verdict": "净利空，不宜作方向一主攻",
                "items": [
                    {
                        "sentiment": "bearish",
                        "published_at": "2026-05-31 16:00:00",
                        "title": "电力企业受监管约谈",
                    }
                ],
            }
        ],
        "macro_items": [],
    }
    text = format_analyzed_news_for_prompt(overlay, analysis)
    assert "全量 100 条" in text
    assert "净利空" in text
    assert "电力企业受监管约谈" in text
    assert "方向一主攻" in text or "勿作方向一主攻" in text


def test_friday_weekend_collision_in_prompt() -> None:
    analysis = analyze_post_bar_news(
        [
            {
                "title": "电力企业受成本上升压力",
                "digest": "利空",
                "published_at": "2026-05-31 16:00:00",
                "enrichment": {
                    "impacts": [{"sector": "电力", "sentiment": "bearish"}],
                },
            }
        ],
        ["电力"],
        sector_top5=[{"name": "电力", "change_pct": 3.1}],
    )
    assert analysis.get("friday_weekend_collision")
    overlay = {"bar_date": "2026-05-29", "as_of": "2026-05-31", "count": 1, "lookback_hours": 48}
    text = format_analyzed_news_for_prompt(overlay, analysis)
    assert "对撞" in text
    assert "电力" in text
