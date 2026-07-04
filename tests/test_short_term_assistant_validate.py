# -*- coding: utf-8 -*-

from pathlib import Path

from src.services.short_term_assistant_validate import (
    build_validation_retry_prompt,
    extract_all_reco_tickets,
    names_compatible,
    validate_assistant_practice_output,
)
from src.services.short_term_chat_context import build_short_term_chat_memory_snapshot


def _good_practice_md() -> str:
    def _dir(n: int, title: str, c1: str, n1: str, c2: str, n2: str) -> str:
        return f"""
方向{n}：{title}
- 核心逻辑：因资金轮动故只做同板块低位分歧。
- 推荐票1：{c1} {n1}
  - 理由：主线龙头，量比放大，符合方向主题。
  - 买点：09:35-10:00；价格≥7.30；量比≥1.2；形态：分时均线企稳
  - 止损/止盈：-1.5% / +8%
- 推荐票2：{c2} {n2}
  - 理由：同板块跟风，形态相近。
  - 买点：09:40-10:15；价格≥4.50；量比≥1.0；形态：弱转强
  - 止损/止盈：-1.5% / +8%
- 建议仓位：单票2%
"""

    reco = (
        _dir(1, "【低吸】电力", "600726", "华电能源", "000539", "粤电力A")
        + _dir(2, "【趋势】煤炭", "601001", "晋控煤业", "601699", "潞安环能")
        + _dir(3, "【潜伏】电力", "600744", "华银电力", "600509", "天富能源")
    )
    return """
### 资金轮动与跷跷板
- **高低切换**：电力吸金，半导体失血。

三、次日实战推荐
""" + reco


def test_names_compatible() -> None:
    assert names_compatible("华电能源", "华电能源")
    assert names_compatible("粤电力A", "粤电力Ａ")
    assert not names_compatible("东鹏饮料", "维科精华")


def test_validate_good_structure() -> None:
    vr = validate_assistant_practice_output(
        _good_practice_md(),
        message="次日推荐",
        snapshot={},
    )
    assert vr.direction_count >= 3
    assert vr.unique_code_count == 6
    assert vr.buy_point_count >= 3
    # 不在涨停池的票仅 warning，不阻断
    assert vr.errors == [] or all("张冠李戴" not in e for e in vr.errors)


def test_validate_catches_mixed_sector_and_shared_buy() -> None:
    bad = """
### 资金轮动与跷跷板
- 抽血效应明显。

三、次日实战推荐

方向1：【低吸】汽车零部件
- 核心逻辑：因防御轮动。
- 推荐票1：002806 华锋股份（汽车零部件）
- 推荐票2：600726 华电能源（作为同板块能源防御标的，提供板块联动支撑）
- 买点条件：09:35-10:00，价格≤13.80，量比≥1.2

方向2：【趋势】新能源
- 推荐票1：600110 诺德股份（x）
- 推荐票2：000539 粤电力A（联动）
- 买点条件：13:00-13:30，量比≥1.0

方向3：【接力】专用设备
- 推荐票1：603011 合锻智能（z）
- 推荐票2：603324 盛剑科技（w）
- 买点条件：10:00-10:30，量比≥1.5
"""
    snap = build_short_term_chat_memory_snapshot(cache_only=True)
    vr = validate_assistant_practice_output(
        bad, message="次日实战推荐", snapshot=snap
    )
    assert not vr.ok
    joined = "\n".join(vr.errors)
    assert "分票" in joined or "板块" in joined or "600726" in joined


def test_validate_catches_duplicates_and_wrong_name() -> None:
    bad = """
### 资金轮动与跷跷板
- 抽血效应明显。

三、次日实战推荐

方向1：【低吸】电力
- 推荐票1：600726 华电能源（x）
- 推荐票2：000539 粤电力A（y）
- 买点条件：09:35-10:00，量比≥1.2

方向2：【趋势】酒
- 推荐票1：600152 东鹏饮料（错名）
- 推荐票2：600152 同上（凑数）
- 买点条件：13:00-13:30，量比≥1.0

方向3：【接力】电力
- 推荐票1：600726 华电能源（重复）
- 推荐票2：600162 香江控股（z）
- 买点条件：10:00-10:30，量比≥1.5
"""
    snap = build_short_term_chat_memory_snapshot(cache_only=True)
    vr = validate_assistant_practice_output(bad, message="次日实战推荐", snapshot=snap)
    assert not vr.ok
    joined = "\n".join(vr.errors)
    assert "重复" in joined or "600726" in joined
    assert "同上" in joined or "凑数" in joined or "双倍" in joined
    assert "600152" in joined or "张冠李戴" in joined


def test_extract_all_reco_tickets_includes_duplicates() -> None:
    md = "推荐票1：600726 A\n推荐票2：600726 B\n"
    tickets = extract_all_reco_tickets(md)
    assert len(tickets) == 2
    assert tickets[0][0] == tickets[1][0]


def test_build_validation_retry_prompt_lists_errors() -> None:
    from src.services.short_term_assistant_validate import PracticeValidationResult

    vr = PracticeValidationResult(ok=False, errors=["方向数不足", "重复代码"])
    prompt = build_validation_retry_prompt(vr)
    assert "产出质检未通过" in prompt
    assert "方向数不足" in prompt


def test_validate_archived_bad_report() -> None:
    path = Path(__file__).resolve().parents[1] / "reports" / "assistant_practice_20260529.md"
    if not path.is_file():
        return
    body = path.read_text(encoding="utf-8")
    snap = build_short_term_chat_memory_snapshot(cache_only=True)
    vr = validate_assistant_practice_output(body, message="次日推荐", snapshot=snap)
    assert not vr.ok


def test_market_review_only_skips_practice_strict() -> None:
    from src.services.short_term_assistant_validate import validate_assistant_market_output

    msg = "请做今日极致复盘：八节大纲"
    md = """
### 一、客观数据与多周期对比
上证 4068 点 -0.73%，深证 13800 点 -1.81%，创业板 2037 点 -2.11%。上涨 1542 / 下跌 3883。成交额 33405 亿，炸板率 51%。

### 二、资金行为与核心矛盾
### 资金轮动与跷跷板
- **主力行为**：因为主力净流出 1233 亿，所以高位承压。
- **北向行为**：因为北向净卖 40 亿，所以外资偏空。
- **游资行为**：因为炸板率 51%，所以接力难。
- **为什么抽血**：因为电力吸金所以建筑失血。
- **怎么抽**：电力 +55 亿 → 建筑 -6.5% → 宽度弱。
- **资金真实意图**：高低切换防守。
- **今日最大矛盾**：指数稳 vs 宽度弱。

### 三、板块轮动与新闻驱动
电力【新闻驱动】政策。【资金逻辑】+55亿。【因果链】因为政策所以涨。建筑【新闻驱动】无。【资金逻辑】流出。【因果链】因为抽血所以跌。

### 四、情绪
三种情景 A B C 45% 35% 20%，触发北向与炸板率，市场含义宽度偏弱。

### 五、风险提示
主力净流出>1500亿需警惕；监控成交额与连板高度。

### 六、外部观点对照
已调用 search_market_review，当日无有效结果；本地结论退潮。

### 七、总结
数据弱、资金防守、情绪退潮。

### 八、依据说明
market_facts + get_hot_sectors + get_market_capital_flow。
""" + ("因为所以导致因果补充。" * 40)
    vr_practice = validate_assistant_practice_output(md, message=msg, snapshot={})
    assert vr_practice.ok
    vr_market = validate_assistant_market_output(md, message=msg)
    assert vr_market.ok


def test_market_review_date_mismatch_fails() -> None:
    from src.services.short_term_assistant_validate import validate_assistant_market_output

    body = (
        "**极致复盘（2026-06-01）**\n"
        "### 一、客观数据\n上证 4057 点。全市场成交额 28967 亿元。\n"
        "### 二、资金行为\n### 资金轮动与跷跷板\n"
        "主力因为流出所以弱。北向因为卖所以弱。因为所以导致因为所以。\n"
        "**资金真实意图**：防守。\n"
        "### 三、板块\n电力【新闻驱动】x【资金逻辑】y【因果链】z\n"
        "### 四、情绪\n三种情景 A/B/C：50%/30%/20%，触发见北向。\n"
        "### 五、风险提示\n风险 x\n### 六、外部观点对照\nsearch_market_review 无\n"
        "### 七、总结\n总结\n### 八、依据说明\n依据。\n"
    ) + ("因为所以导致因果补充。" * 40)
    vr = validate_assistant_market_output(
        body,
        message="极致复盘",
        expected_bar_date="2026-06-02",
    )
    assert not vr.ok
    assert any("正文标题日期不一致" in e for e in vr.errors)


def test_pick_market_only_continuation_chunk_section5() -> None:
    from src.services.short_term_assistant_validate import (
        PracticeValidationResult,
        pick_market_only_continuation_chunk,
    )

    vr = PracticeValidationResult(ok=False, errors=["缺章节"])
    body = "### 一\n### 资金轮动与跷跷板\n- x\n" + "y" * 500
    body += "\n### 三、板块轮动与新闻驱动\n"
    body += "\n### 四、情绪阶段与明日情景预测\n"
    assert pick_market_only_continuation_chunk(body, vr) == "5678"


def test_market_qc_allows_board_ladder_names_in_parens() -> None:
    from src.services.short_term_assistant_validate import validate_assistant_market_output

    body = (
        "### 一、客观数据\n上证 4057 点。全市场成交额 28967 亿元。\n"
        "最高连板 4 板（粤电力A、合锻智能）见 board_ladder。\n"
        "### 二、资金行为\n### 资金轮动与跷跷板\n"
        "主力因为流出所以弱。北向因为卖所以弱。因为所以导致因为所以。\n"
        "**资金真实意图**：防守。\n"
        "### 三、板块\n| 电力 | +1% | **新闻驱动** x | **资金逻辑** y | **因果链** z |\n"
        "### 四、情绪\n| A – 退潮 | 55% | 触发 | 含义 |\n"
        "| B – 反弹 | 30% | 触发 | 含义 |\n"
        "| C – 分化 | 15% | 触发 | 含义 |\n"
        "### 五、风险提示\n风险 x\n### 六、外部观点对照\nsearch_market_review 无\n"
        "### 七、总结\n总结\n"
    )
    vr = validate_assistant_market_output(body, message="极致复盘")
    assert "连板高度括号" not in " ".join(vr.errors)


def test_market_qc_blocks_stock_code_in_board_parens() -> None:
    from src.services.short_term_assistant_validate import validate_assistant_market_output

    body = (
        "### 一、客观数据\n上证 4057 点。全市场成交额 28967 亿元。\n"
        "最高连板 4 板（000539、603011）。\n"
        "### 二、资金行为\n### 资金轮动与跷跷板\n"
        "主力因为流出所以弱。北向因为卖所以弱。因为所以导致因为所以。\n"
        "**资金真实意图**：防守。\n"
        "### 三、板块\n| 电力 | +1% | **新闻驱动** x | **资金逻辑** y | **因果链** z |\n"
        "### 四、情绪\n| A – 退潮 | 55% | 触发 | 含义 |\n"
        "| B – 反弹 | 30% | 触发 | 含义 |\n"
        "| C – 分化 | 15% | 触发 | 含义 |\n"
        "### 五、风险提示\n### 六、外部观点对照\n观点\n### 七、总结\n"
    )
    vr = validate_assistant_market_output(body, message="极致复盘")
    assert any("连板高度括号" in e for e in vr.errors)


def test_truncated_market_output_fails_validation() -> None:
    from src.services.short_term_assistant_validate import validate_assistant_market_output

    body = (
        "### 一、客观数据\n上证 4068 点。全市场成交额 33404 亿元。\n"
        "### 二、资金行为\n### 资金轮动与跷跷板\n"
        "主力因为流出所以弱。北向因为卖所以弱。因为所以导致因为所以。\n"
        "**资金真实意图**：防守。\n"
        "### 三、板块\n**新闻驱动** x **资金逻辑** y **因果链** z\n"
        "### 四、情绪\n| A – 退潮 | 55% | 触发 | 含义 |\n"
    )
    vr = validate_assistant_market_output(body, message="极致复盘")
    assert not vr.ok


def test_merge_continued_market_content() -> None:
    from src.services.short_term_assistant_validate import merge_continued_market_content

    head = "### 二、资金\n- **结论**"
    tail = "### 三、板块轮动\n电力强势。"
    merged = merge_continued_market_content(head, tail)
    assert "三、板块轮动" in merged
    assert merged.startswith("### 二、")


def test_pick_market_only_continuation_chunk() -> None:
    from src.services.short_term_assistant_validate import (
        PracticeValidationResult,
        pick_market_only_continuation_chunk,
    )

    vr = PracticeValidationResult(ok=False, errors=["缺章节"])
    assert pick_market_only_continuation_chunk("### 一、数据\n", vr) == "12"
    body = "### 一\n### 资金轮动与跷跷板\n- x\n" + "y" * 500
    assert pick_market_only_continuation_chunk(body, vr) == "34"
    body2 = body + "\n### 三、板块轮动\n"
    assert pick_market_only_continuation_chunk(body2, vr) == "34"
    body3 = body2 + "\n### 四、情绪阶段与明日情景预测\n"
    assert pick_market_only_continuation_chunk(body3, vr) == "5678"


def test_build_continuation_retry_prompt_chunked() -> None:
    from src.services.short_term_assistant_validate import build_continuation_retry_prompt

    p12 = build_continuation_retry_prompt("partial", chunk="12")
    assert "只写" in p12 and "资金轮动" in p12
    p34 = build_continuation_retry_prompt("partial", chunk="34")
    assert "板块轮动与新闻驱动" in p34 and "情绪阶段" in p34
    assert "不要任何股票代码" in build_continuation_retry_prompt("x", chunk="5")


def test_practice_requires_non_limit_tickets_when_pool_exists() -> None:
    md = """
三、次日实战推荐
方向1：【接力】电力
- 推荐票1：000539 粤电力A
  - T日走势：涨幅10.02%、4连板、换手10.0%、炸板0次
  - 持续性证据：资金：流入；新闻：政策催化；量价：放量上行
  - 理由：T日10.02% 4连板，强于同板块票。
  - 买点：09:35-10:00；价格≥9.70；量比≥1.2；形态：企稳
  - 止损/止盈：-1.5% / +8%
- 推荐票2：002081 金螳螂
  - T日走势：涨幅10.06%、2连板、换手9.0%、炸板0次
  - 持续性证据：资金：流入；新闻：订单；量价：放量
  - 理由：T日10.06% 2连板。
  - 买点：09:40-10:10；价格≥6.80；量比≥1.2；形态：企稳
  - 止损/止盈：-1.5% / +8%
方向2：【接力】电力
- 推荐票1：000539 粤电力A
  - T日走势：涨幅10.02%、4连板、换手10.0%、炸板0次
  - 持续性证据：资金：流入；新闻：政策催化；量价：放量上行
  - 理由：同上。
  - 买点：09:35-10:00；价格≥9.70；量比≥1.2；形态：企稳
  - 止损/止盈：-1.5% / +8%
- 推荐票2：002081 金螳螂
  - T日走势：涨幅10.06%、2连板、换手9.0%、炸板0次
  - 持续性证据：资金：流入；新闻：订单；量价：放量
  - 理由：同上。
  - 买点：09:40-10:10；价格≥6.80；量比≥1.2；形态：企稳
  - 止损/止盈：-1.5% / +8%
方向3：【接力】电力
- 推荐票1：000539 粤电力A
  - T日走势：涨幅10.02%、4连板、换手10.0%、炸板0次
  - 持续性证据：资金：流入；新闻：政策催化；量价：放量上行
  - 理由：同上。
  - 买点：09:35-10:00；价格≥9.70；量比≥1.2；形态：企稳
  - 止损/止盈：-1.5% / +8%
- 推荐票2：002081 金螳螂
  - T日走势：涨幅10.06%、2连板、换手9.0%、炸板0次
  - 持续性证据：资金：流入；新闻：订单；量价：放量
  - 理由：同上。
  - 买点：09:40-10:10；价格≥6.80；量比≥1.2；形态：企稳
  - 止损/止盈：-1.5% / +8%
"""
    snap = {
        "market_facts": {
            "limit_pool_summary": {
                "leaders": [
                    {"code": "000539", "name": "粤电力A", "change_pct": 10.02, "boards": 4},
                    {"code": "002081", "name": "金螳螂", "change_pct": 10.06, "boards": 2},
                ]
            }
        }
    }
    vr = validate_assistant_practice_output(
        md,
        message="次日推荐",
        snapshot=snap,
        practice_append_only=True,
    )
    assert not vr.ok
    assert any("非涨停趋势票不足" in e for e in vr.errors)
    assert any("不得全方向【接力】" in e for e in vr.errors)
