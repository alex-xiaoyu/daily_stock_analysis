# -*- coding: utf-8 -*-
"""
A股短线选票核心策略系统（Agent / Skill 真源）。

以情绪周期为纲：先判阶段 → 再选票 → 严格执行。
目标为正期望（小亏大赚），非追求单票 100% 胜率。
"""

from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

FRAMEWORK_VERSION = "2.0"

_EMPTY_PHASES = frozenset({"ice_chaos", "divergence"})
_CLIMAX_PHASES = frozenset({"climax"})
_FERMENT_PHASES = frozenset({"startup"})

# 主线板块示例（LLM 须结合 sector_rankings 动态判断，此处为偏好关键词）
_MAINLINE_SECTOR_HINTS = (
    "元件",
    "电力",
    "玻纤",
    "集成电路",
    "数字媒体",
    "电子",
    "通信",
    "新能源",
)


def participation_mode_for_phase(phase: str) -> str:
    if phase in _EMPTY_PHASES:
        return "empty_or_minimal"
    if phase in _CLIMAX_PHASES:
        return "light_only"
    return "full"


def primary_play_style_for_phase(phase: str, *, broken_rate: Optional[float] = None) -> str:
    """
    relay | low_absorb | mixed_low_absorb_primary

    高潮/退潮/冰点偏低吸；发酵/主升偏接力。
    """
    br_high = broken_rate is not None and float(broken_rate) > 0.5
    if phase in ("ice_chaos", "divergence"):
        return "low_absorb"
    if phase == "climax" or br_high:
        return "mixed_low_absorb_primary"
    if phase in _FERMENT_PHASES:
        return "relay"
    return "mixed_low_absorb_primary"


def _env_reco_cap(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or str(raw).strip() == "":
        return default
    try:
        return max(0, int(raw))
    except (TypeError, ValueError):
        return default


def max_recommendations_for_mode(participation_mode: str, default_top_n: int = 10) -> int:
    """
  推荐表行数上限（与 LLM recommendation_target_n 一致）：
  - 冰点/退潮 empty_or_minimal：默认 5
  - 高潮 light_only：默认 7
  - 发酵/主升 full：默认 min(10, default_top_n)
    """
    if participation_mode == "empty_or_minimal":
        return _env_reco_cap("SHORT_TERM_MAX_RECO_ICE_DIVERGENCE", 5)
    if participation_mode == "light_only":
        cap = _env_reco_cap("SHORT_TERM_MAX_RECO_CLIMAX", 7)
        return min(cap, default_top_n)
    cap = _env_reco_cap("SHORT_TERM_MAX_RECO_FULL", 10)
    return min(cap, default_top_n)


def build_trading_framework(
    *,
    phase: str,
    phase_label: str,
    limit_summary: Optional[Dict[str, Any]] = None,
    stats: Optional[Dict[str, Any]] = None,
    broken_rate: Optional[float] = None,
) -> Dict[str, Any]:
    limit_summary = limit_summary or {}
    stats = stats or {}
    mode = participation_mode_for_phase(phase)
    br = broken_rate if broken_rate is not None else limit_summary.get("broken_rate")
    max_boards = int(limit_summary.get("max_boards") or 0)
    limit_cnt = int(limit_summary.get("count") or 0)
    limit_up = stats.get("limit_up_count")
    play_style = primary_play_style_for_phase(phase, broken_rate=br)

    high_broken = br is not None and float(br) > 0.5

    position_caps = {
        "max_total_position_pct": 20 if phase in _CLIMAX_PHASES or high_broken else 30,
        "max_single_position_pct": 10 if phase in _CLIMAX_PHASES or high_broken else 15,
        "ice_or_divergence_max_total_pct": 5,
        "ice_or_divergence_max_single_pct": 3,
    }
    if mode == "empty_or_minimal":
        position_caps["max_total_position_pct"] = position_caps["ice_or_divergence_max_total_pct"]
        position_caps["max_single_position_pct"] = position_caps["ice_or_divergence_max_single_pct"]

    system_principles: List[str] = [
        "目标：正期望（小亏大赚），不追求单票胜率 100%。",
        "选票三步：①情绪周期定位（决定打法）②主线+龙头过滤 ③买点+风控。",
        "禁止无脑追高或无脑低吸；阶段与打法必须一致。",
        f"仓位铁律（当前阶段 {phase_label}）：单票≤{position_caps['max_single_position_pct']}%，"
        f"总仓≤{position_caps['max_total_position_pct']}%。",
        "数据源：AKShare（主力/日线）+ Tushare（筹码）+ 本地缓存 + 龙虎榜人工辅助。",
    ]

    emotion_cycle_guide: List[Dict[str, str]] = [
        {
            "phase": "ice_chaos",
            "label": "冰点/回暖",
            "signals": "涨停<50，炸板率偏高",
            "play": "低吸为主，轻仓试错首板/弱转强",
        },
        {
            "phase": "startup",
            "label": "发酵/主升",
            "signals": "涨停80~150，连板高度3~5板，炸板率适中",
            "play": "接力/追涨停为主，攻击前排龙头",
        },
        {
            "phase": "climax",
            "label": "高潮",
            "signals": "涨停>100，最高4板+，炸板率>50%",
            "play": "极轻仓；前排低位接力或炸板后低吸，禁中后排追高",
        },
        {
            "phase": "divergence",
            "label": "退潮",
            "signals": "炸板率持续高、连板断层、高标杀跌",
            "play": "空仓或极轻，观望",
        },
    ]

    participation_rules: List[str] = [
        f"当前：{phase_label}（{phase}），参与模式={mode}，主打法={play_style}。",
    ]
    reco_cap = max_recommendations_for_mode(mode)
    if mode == "empty_or_minimal":
        participation_rules.extend(
            [
                f"冰点/退潮：推荐表最多 {reco_cap} 只、极轻仓≤3%，禁止接力追高。",
                "Agent 须先输出「今日情绪阶段+明日预期」，再给票池。",
            ]
        )
    elif mode == "light_only":
        participation_rules.extend(
            [
                f"高潮期：最多 {reco_cap} 只，优先分数最高、量比达标，轻仓执行。",
                "混合打法：以低吸接力为主（炸板后或 09:40~10:30 温和放量），禁纯追一字/高位板。",
                "前排接力示例逻辑：跟踪池高分+主线+低炸板史；补涨/低吸作备选。",
            ]
        )
    else:
        participation_rules.append(
            "发酵/主升：可积极接力前排，仍须全部通过必选过滤器。"
        )

    mandatory_filters: List[str] = [
        "【必选·全部通过才进推荐表】",
        f"主线板块：涨幅前排且有持续性（参考 sector_rankings；示例关键词：{', '.join(_MAINLINE_SECTOR_HINTS[:5])}等），拒绝一日游。",
        "连板/强度：优先 2~4 连板前排（涨停基因），或首板放量强势。",
        "资金/情绪：量比≥1.5（09:40~10:30）；主力净流入/净比为正；龙虎榜游资活跃（有则写进理由）。",
        "技术：多头排列或回踩支撑；换手适中；筹码集中（缺失→高换手+成本估算降权）。",
        "风险剔除：多次炸板（break_count 高）、缩量一字、无板块共振、负面新闻。",
    ]

    bonus_filters: List[str] = [
        "【加分·提升优先级】",
        "低位接力：炸板后回封预期或回调首阴反包。",
        "补涨空间大：同板块滞涨龙头。",
        "竞价/早盘异动强（高开 2%~9% 且量能配合）。",
    ]

    play_styles: List[Dict[str, Any]] = [
        {
            "id": "relay_chase",
            "label": "追涨停/接力",
            "suitable_phases": "发酵/主升早期",
            "entry": "09:40~10:30，价格≥触发价且量比≥1.2（强势≥1.5）",
            "stop": "买点 -1.5%",
            "take_profit": "+8%~+10% 分批，或次日高点",
            "risk": "炸板率高→只做低位/前排，封单强才上",
        },
        {
            "id": "low_absorb",
            "label": "低吸",
            "suitable_phases": "高潮/退潮/冰点回暖",
            "entry": "炸板后回调、首阴反包、次日低开企稳、尾盘潜伏（量比温和）",
            "stop": "买点 -1.5%",
            "take_profit": "+8%~+10%",
            "risk": "须主线+反包潜力，禁纯弱势股",
        },
        {
            "id": "mixed",
            "label": "混合（高潮推荐）",
            "suitable_phases": "高潮",
            "entry": "低吸接力为主：炸板后前排或 09:40~10:30 温和放量",
            "note": "避免纯追一字/高位板",
        },
    ]

    strategies: List[Dict[str, str]] = [
        {
            "id": "weak_to_strong",
            "label": "弱转强+首阴反包",
            "when": "强势回调首阴后次日反包；补涨/回调龙头第二波。",
            "play_style": "低吸",
            "candidate_types": "低吸票、补涨票",
        },
        {
            "id": "low_absorb_relay",
            "label": "低吸接力",
            "when": "量比达标未板，或炸板后低吸前排。",
            "play_style": "低吸/混合",
            "candidate_types": "低吸票、接力票",
        },
        {
            "id": "main_wave",
            "label": "主升浪",
            "when": "涨停基因+多头排列+主线；尾盘T+1或次日早盘。",
            "play_style": "接力",
            "candidate_types": "趋势票、接力票",
        },
        {
            "id": "etf_rotation",
            "label": "ETF/板块轮动",
            "when": "个股风险高时分歧日，动量+均线选强势ETF。",
            "play_style": "板块轮动",
            "candidate_types": "板块轮动",
        },
    ]

    risk_control: List[str] = [
        f"单票≤{position_caps['max_single_position_pct']}%，总仓≤{position_caps['max_total_position_pct']}%。",
        "止损：买点 -1.5% 必出。",
        "止盈：+8%~+10% 分批减，或次日高点出。",
        "炸板率>50%：减仓观望，禁中后排接力。",
        "现实预期：接力胜率约 45~55%，低吸可更高；靠盈亏比+情绪纪律盈利；高潮期减少交易频率。",
    ]

    data_priority: List[str] = [
        "优先读 JSON 本地缓存（short_term_stock_data / short_term_market）。",
        "资金流：skill zjlx → AKShare stock_individual_fund_flow → Tushare。",
        "筹码：Tushare → AKShare stock_cyq_em；缺失则评分降权+换手/龙虎榜替代。",
        "闭环：每周 AKShare + backtesting 验证票池（脚本待接）；参考 myhhub/stock、KHunter 五维评分思路。",
    ]

    daily_output_template: List[str] = [
        "一、大盘情绪总结（阶段+关键数据+明日预期+总仓位）— 必须先写",
        "二、票池表：优先级|代码|名称|总分|类型|打法(接力/低吸)|买点|仓位|止损|止盈|禁做|理由",
        "三、执行纪律（仓位、止损止盈、不参与条件）",
        "四、风险提示 + 昨日验证（若有 review_log_summary）",
    ]

    recommendation_table_rules: List[str] = [
        "表格须含「打法」列：接力 或 低吸（与 trading_framework.primary_play_style 一致）。",
        "买点=价格+量比+时间窗；止损=-1.5%；止盈=+8%~+10%。",
        "类型用 candidate_type_label；理由写主线/连板/资金/量比等客观信号。",
    ]
    if mode == "empty_or_minimal":
        recommendation_table_rules.insert(
            0, f"冰点/退潮最多 {reco_cap} 行，极轻仓≤3%，禁止接力追高。"
        )
    elif mode == "light_only":
        recommendation_table_rules.insert(
            0, f"高潮期最多 {reco_cap} 只，且优先低吸/混合打法。"
        )
    else:
        recommendation_table_rules.insert(
            0, f"发酵/主升最多 {reco_cap} 只，须全部通过必选过滤器。"
        )

    return {
        "version": FRAMEWORK_VERSION,
        "participation_mode": mode,
        "primary_play_style": play_style,
        "phase": phase,
        "phase_label": phase_label,
        "system_principles": system_principles,
        "emotion_cycle_guide": emotion_cycle_guide,
        "indicators": {
            "limit_up_pool_count": limit_cnt,
            "max_boards": max_boards,
            "broken_rate": br,
            "limit_up_count": limit_up,
            "limit_down_count": stats.get("limit_down_count"),
            "up_ratio": stats.get("up_ratio"),
        },
        "position_caps": position_caps,
        "participation_rules": participation_rules,
        "mandatory_filters": mandatory_filters,
        "bonus_filters": bonus_filters,
        "play_styles": play_styles,
        "strategies": strategies,
        "risk_control": risk_control,
        "data_priority": data_priority,
        "daily_output_template": daily_output_template,
        "recommendation_table_rules": recommendation_table_rules,
        "max_recommendations": max_recommendations_for_mode(mode),
        "force_conservative": high_broken or phase in _CLIMAX_PHASES or phase in _EMPTY_PHASES,
        # 兼容旧字段名
        "win_rate_filters": mandatory_filters + bonus_filters,
    }
