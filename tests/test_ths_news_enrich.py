# -*- coding: utf-8 -*-
"""THS 快讯 enrich。"""

from src.services.ths_news_enrich import enrich_news_item, enrich_items_batch
from src.services.post_bar_news_analysis import analyze_post_bar_news


def test_enrich_oil_cross_impact() -> None:
    item = enrich_news_item(
        {
            "title": "国际油价大涨 霍尔木兹局势紧张",
            "digest": "",
            "stocks": [],
        }
    )
    en = item["enrichment"]
    sectors = {i["sector"]: i["sentiment"] for i in en["impacts"]}
    assert sectors.get("油气") == "bullish"
    assert sectors.get("电力") == "bearish"


def test_enrich_direct_stock() -> None:
    item = enrich_news_item(
        {
            "title": "公司获新能源汽车零部件供应资格",
            "digest": "",
            "stocks": [{"code": "002806", "name": "华锋股份"}],
        }
    )
    en = item["enrichment"]
    assert en["linked_codes"][0]["code"] == "002806"
    assert en["relevance"] == "high"


def test_analyze_news_hit_codes_with_pool() -> None:
    items = enrich_items_batch(
        [
            {
                "title": "中标重大订单 新能源扩产",
                "digest": "利好",
                "published_at": "2026-05-31 10:00:00",
                "stocks": [{"code": "600110", "name": "诺德股份"}],
            }
        ]
    )
    analysis = analyze_post_bar_news(items, ["新能源"], limit_pool_codes=["600110"])
    assert analysis["news_hit_codes"]
    assert analysis["news_hit_codes"][0]["code"] == "600110"
