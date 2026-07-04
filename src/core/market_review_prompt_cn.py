# -*- coding: utf-8 -*-
"""
A 股大盘复盘 Prompt（强制执行九段式 + 数据/逻辑/策略）。

供 MarketAnalyzer 在 region=cn 且报告语言为中文时使用。
章节定义与 `core_analysis_prompt` 共用真源。
"""

from __future__ import annotations

from typing import Any, Sequence, Tuple

from src.core.core_analysis_prompt import (
    MANDATORY_MARKET_ANALYSIS_TEMPLATE_ZH,
    MARKET_REVIEW_LAYER_TO_SECTIONS_ZH,
    MARKET_REVIEW_SECTION_HEADINGS,
    MARKET_REVIEW_SECTION_PATTERNS,
    OUTPUT_FORMAT_RULES_ZH,
    SECTOR_STOCK_DEPTH_LOGIC_ZH,
)

# 向后兼容：测试与注入逻辑沿用旧名
CN_REQUIRED_SECTION_HEADINGS = MARKET_REVIEW_SECTION_HEADINGS
CN_SECTION_PATTERNS = MARKET_REVIEW_SECTION_PATTERNS

CN_CORE_INDEX_SPECS: Tuple[Tuple[str, str], ...] = (
    ("000001", "上证指数"),
    ("399001", "深证成指"),
    ("399006", "创业板指"),
    ("899050", "北证50"),
    ("000688", "科创50"),
)


def _index_code_key(code: str) -> str:
    digits = "".join(ch for ch in str(code or "") if ch.isdigit())
    return digits[-6:].zfill(6) if digits else ""


def format_cn_core_indices_table(indices: Sequence[Any]) -> str:
    """五大核心指数表格（点位、涨跌幅、量比）。"""
    by_code = {_index_code_key(getattr(i, "code", "")): i for i in indices}
    lines = [
        "| 指数 | 点位 | 涨跌幅 | 量比 | 成交额(亿) | 备注 |",
        "|------|------|--------|------|------------|------|",
    ]
    for code, name in CN_CORE_INDEX_SPECS:
        idx = by_code.get(code)
        if idx is None:
            lines.append(f"| {name} | — | — | — | — | 当日行情未获取 |")
            continue
        vr = getattr(idx, "volume_ratio", None)
        vr_s = f"{float(vr):.2f}" if vr is not None else "—"
        amt = getattr(idx, "amount", 0) or 0
        amt_s = f"{amt / 1e8:.0f}" if amt > 1e6 else (f"{amt:.0f}" if amt else "—")
        chg = getattr(idx, "change_pct", 0) or 0
        cur = getattr(idx, "current", 0) or 0
        lines.append(
            f"| {name} | {cur:.2f} | {chg:+.2f}% | {vr_s} | {amt_s} | — |"
        )
    return "\n".join(lines)


def build_cn_market_review_prompt(
    *,
    date: str,
    market_scope: str,
    indices_table: str,
    stats_block: str,
    sector_block: str,
    news_block: str,
    enrichment_block: str,
    strategy_block: str,
    data_missing_hint: str = "",
) -> str:
    """构建 A 股中文大盘复盘 Prompt。"""
    sections_template = "\n".join(
        f"{heading}\n（本章须含 **📊 数据 / 🧠 逻辑 / 🎯 策略** 三段，可合并为小标题；勿空章。）"
        for heading in MARKET_REVIEW_SECTION_HEADINGS
    )

    return f"""你是一位专业的 A 股市场分析师，请根据【今日市场数据】生成 **{market_scope}** 大盘复盘报告。

{MANDATORY_MARKET_ANALYSIS_TEMPLATE_ZH}

{MARKET_REVIEW_LAYER_TO_SECTIONS_ZH}

{SECTOR_STOCK_DEPTH_LOGIC_ZH}

{OUTPUT_FORMAT_RULES_ZH}

【报告硬性规则】
- 必须输出纯 Markdown；禁止 JSON / 代码块。
- **必须严格按顺序输出以下 9 个章节标题**（文字不可改、不可合并、不可跳过）：
{chr(10).join(f"  - {h}" for h in MARKET_REVIEW_SECTION_HEADINGS)}
- 第 1~8 章：每章用「数据→逻辑→策略」组织；关键数字后附【依据：来源】。
- 第 9 章：汇总主要数据来源清单 + 风险提示 +「建议仅供参考，不构成投资建议」。
- 数字仅来自【今日市场数据】【增强数据】；缺失写「数据缺失」，禁止编造北向/均线/昨日成交额百分比。
- 普跌日不得因个别指数红盘写「高潮/强势」；主板判断优先上证+深成指+主板中位数。

【各章要点】（须完整覆盖三层模板，不可只写数据不写逻辑/策略）
- **一、指数全景**【第一层】：五大指数点位、涨跌幅、量比；与昨日/5日/20日对比（无则标注）。
- **二、量价关系**【第一层】：全市场量额绝对值 + 同比/环比；放量/缩量、价量背离；主力/北向/游资初步判断。
- **三、情绪量化**【第一层】：涨跌家数、涨跌停、炸板率、连板高度、情绪阶段精准判定。
- **四、板块轮动**【第二层】：涨跌幅 Top5 + 为何逆市强/弱 + 资金为何选择/抛弃（因果链）。
- **五、资金面**【第二层】：北向/主力/游资/机构；资金在高位出货还是低位布局（缺失则标注）。
- **六、技术面**【第二层】：均线、K 线形态、背离、支撑压力（无 K 线则定性）。
- **七、核心矛盾与演化**【第二+三层】：今日最大矛盾；明日主/次情景及概率依据。
- **八、实战策略**【第三层】：最优打法、买点特征、仓位、风险与失效条件（可执行，禁止空话）。
- **九、依据说明与风险提示**：列出引用过的数据域（如 short_term_market、新闻标题）。

---

# 今日市场数据

## 日期
{date}

## 核心指数（撰写第一章须逐项引用）
{indices_table}

{stats_block}

{sector_block}

{news_block}

{enrichment_block}

{data_missing_hint}

{strategy_block}

---

# 输出格式（章节标题必须完全一致）

## {date} 大盘复盘

> 一句话：市场状态 + 核心矛盾 + 明日观察。

{sections_template}

---

请直接输出复盘正文，不要输出其他说明文字。
"""
