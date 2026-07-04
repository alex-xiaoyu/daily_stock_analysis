# -*- coding: utf-8 -*-

from src.core.core_analysis_prompt import (
    CAPITAL_FLOW_THINKING_MANDATE_ZH,
    EXECUTABLE_BUY_POINT_MANDATE_ZH,
    FIVE_LAYER_MARKET_ANALYSIS_FLOW_ZH,
    HOT_MONEY_SELECTION_MANDATE_ZH,
    MARKET_WIN_RATE_CORE_PRINCIPLES_ZH,
    NEXT_DAY_PRACTICE_DIVERSITY_MANDATE_ZH,
    build_assistant_analysis_system_addon,
    build_market_query_user_addon,
    is_market_analysis_query,
)
from src.services.short_term_chat_agent import (
    SHORT_TERM_CHAT_SYSTEM,
    build_short_term_chat_system,
)


def test_assistant_system_includes_framework() -> None:
    addon = build_assistant_analysis_system_addon()
    assert "胜率导向" in MARKET_WIN_RATE_CORE_PRINCIPLES_ZH
    assert "第五层：实战策略" in FIVE_LAYER_MARKET_ANALYSIS_FLOW_ZH
    assert "资金为什么选择" in addon or "真假强势" in addon
    assert "抖音" in addon
    assert "大盘理解深度" in SHORT_TERM_CHAT_SYSTEM
    assert "游资选票心法" in HOT_MONEY_SELECTION_MANDATE_ZH
    assert "次日实战独立性" in NEXT_DAY_PRACTICE_DIVERSITY_MANDATE_ZH
    assert "assistant_practice" in NEXT_DAY_PRACTICE_DIVERSITY_MANDATE_ZH
    assert "AP 胜率回测" in NEXT_DAY_PRACTICE_DIVERSITY_MANDATE_ZH
    assert "大盘深度" in NEXT_DAY_PRACTICE_DIVERSITY_MANDATE_ZH
    assert "至少 3 个方向" in NEXT_DAY_PRACTICE_DIVERSITY_MANDATE_ZH
    assert "高低切换" in CAPITAL_FLOW_THINKING_MANDATE_ZH
    assert "抽血" in CAPITAL_FLOW_THINKING_MANDATE_ZH
    assert "买点可执行性" in EXECUTABLE_BUY_POINT_MANDATE_ZH
    assert "买点可执行性" in addon
    assert "禁止抄" in build_short_term_chat_system()
    assert "全局不得重复" in NEXT_DAY_PRACTICE_DIVERSITY_MANDATE_ZH
    assert "次日实战推荐" in build_short_term_chat_system()
    assert "五层" in build_market_query_user_addon()
    assert is_market_analysis_query("今天推荐票池是什么")
    assert is_market_analysis_query("请分析大盘")
    assert is_market_analysis_query("请做今日极致复盘")
    from src.core.core_analysis_prompt import (
        is_market_review_only_query,
        is_practice_recommendation_query,
    )

    assert is_market_review_only_query("请做今日极致复盘")
    assert is_market_review_only_query(
        "请做今日极致复盘（仅大盘八节，不要荐股）：禁止输出「三、次日实战推荐」"
    )
    assert not is_practice_recommendation_query(
        "请做今日极致复盘（仅大盘八节，不要荐股）：禁止输出「三、次日实战推荐」"
    )
    assert not is_practice_recommendation_query("请做今日极致复盘")
    assert is_practice_recommendation_query("次日推荐")
    assert build_short_term_chat_system().count("第五层") >= 1
