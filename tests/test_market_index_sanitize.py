# -*- coding: utf-8 -*-

from src.services.short_term_market_facts import sanitize_market_index_rows
from src.services.short_term_assistant_validate import (
    _detect_index_price_errors,
    validate_assistant_market_output,
)


def test_sanitize_index_discards_stock_price_uses_last_close() -> None:
    rows = [
        {
            "code": "000001",
            "name": "上证指数",
            "instrument_type": "index",
            "current": 10.93,
            "change_pct": 2.53,
            "status": "ok",
            "period_returns": {"last_close": 4068.57, "vs_prev_day_pct": -0.73},
        }
    ]
    out = sanitize_market_index_rows(rows)
    assert out[0]["current"] == 4068.57
    assert out[0]["change_pct"] == -0.73
    assert out[0]["status"] == "ok"
    assert "price_note" in out[0]


def test_sanitize_keeps_good_tencent_current_when_daily_polluted() -> None:
    rows = [
        {
            "code": "000001",
            "name": "上证指数",
            "instrument_type": "index",
            "current": 4083.97,
            "change_pct": -0.81,
            "status": "ok",
            "source": "a_stock_data.tencent_quote",
            "period_returns": {"last_close": 10.93, "vs_prev_day_pct": -0.81},
        }
    ]
    out = sanitize_market_index_rows(rows)
    assert out[0]["current"] == 4083.97
    assert out[0]["status"] == "ok"
    assert "last_close" not in (out[0].get("period_returns") or {})


def test_detect_index_change_pct_column_swap() -> None:
    bad = (
        "### 一、客观数据\n"
        "| **上证指数** | 4068.57 点<br>日涨幅 **+2.53%** | 5日‑1.08% |\n"
        "| **创业板指** | 4037.95 点 | 5日 +2.53% |\n"
        "### 二、\n上证‑0.73%"
    )
    assert _detect_index_price_errors(bad)
    vr = validate_assistant_market_output(bad, message="极致复盘")
    assert not vr.ok


def test_detect_turnover_errors() -> None:
    from src.services.short_term_assistant_validate import _detect_turnover_errors

    bad = "### 一、客观数据\n| 成交额 | 15.0 亿元（环比-0.01%） |\n### 二、"
    assert _detect_turnover_errors(bad)
    good = "全市场成交额 33405 亿元"
    assert not _detect_turnover_errors(good)
    # 千分位空格 / 窄不换行空格不应误报为 405 亿
    spaced = "全市场成交额\t33\u202f405\u202f亿元（环比-0.01%）"
    assert not _detect_turnover_errors(spaced)
    br_false = (
        "成交额环比回升至正增长（> 0.5%）<br>• 主力净流入出现转折（净流入 > +200 亿元）"
    )
    assert not _detect_turnover_errors(br_false)
    sec1_bad = "### 一、客观数据\n| 成交额 | 15.0 亿元 |\n### 二、资金"
    assert _detect_turnover_errors(sec1_bad)


def test_three_scenarios_table_format() -> None:
    from src.services.short_term_assistant_validate import _has_three_scenarios

    md = """
| A. 继续深度退潮（高概率≈55%） | 55% | 触发主力流出 | 空仓 |
| B. 短线技术反弹（中概率≈30%） | 30% | 北向转正 | 轻仓 |
| C. 突发跌停潮（低概率≈15%） | 15% | 炸板率>65% | 全退 |
"""
    assert _has_three_scenarios(md)

    md_dash = """
### 四、情绪阶段与明日情景预测
| 情景 | 概率 | 触发条件 | 市场含义 |
| A – 继续退潮 | 55% | 炸板率≥55% | 防守 |
| B – 短线反弹 | 30% | 北向净买 | 局部修复 |
| C – 触底回暖 | 15% | 炸板率<40% | 宽度改善 |
"""
    assert _has_three_scenarios(md_dash)


def test_detect_turnover_spaced_thousands() -> None:
    from src.services.short_term_assistant_validate import _detect_turnover_errors

    assert not _detect_turnover_errors("全市场成交额：33 404.5 亿元（market_stats.total_amount）")
    assert not _detect_turnover_errors("全市场成交额：3 3404.5 亿元")
    assert not _detect_turnover_errors("全市场成交额：33\u202f404.5\u202f亿元")


def test_sector_markers_accept_bold_or_brackets() -> None:
    from src.services.short_term_assistant_validate import validate_assistant_market_output

    md = """
### 一、客观数据
上证 4068 点。成交额 33405 亿元。
### 二、资金行为
### 资金轮动与跷跷板
主力因为流出所以弱。北向因为卖所以弱。因为所以导致因为所以。
**资金真实意图**：高低切换防守。
### 三、板块
**新闻驱动** x **资金逻辑** y **因果链** z
### 四、情绪
三种情景 A B C 45% 35% 20%
### 五、风险提示
炸板率
### 六、外部观点对照
search_market_review 无结果
### 七、总结
退潮防守
### 八、依据说明
market_facts
""" + ("因为所以" * 10)
    vr = validate_assistant_market_output(md, message="极致复盘")
    assert not any("第三节" in e for e in vr.errors)


def test_detect_index_price_errors_in_markdown() -> None:
    bad = "### 一、客观数据\n上证指数收盘 10.93 点，涨幅 +2.53%"
    assert _detect_index_price_errors(bad)
    vr = validate_assistant_market_output(bad, message="极致复盘")
    assert not vr.ok


def test_assistant_market_report_passes_qc() -> None:
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "reports" / "assistant_market_20260529.md"
    if not path.is_file():
        return
    body = path.read_text(encoding="utf-8").split("⚠️")[0].strip()
    vr = validate_assistant_market_output(
        body,
        message="极致复盘 外部观点对照 不要荐股",
    )
    assert vr.ok, vr.errors
