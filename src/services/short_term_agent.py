# -*- coding: utf-8 -*-
"""短线复盘：LLM 定性解读（情绪周期 + 跟踪池操作推荐）。"""

from __future__ import annotations

import json
import logging
import os
from typing import Any, Dict, List, Optional

from src.agent.factory import get_tool_registry
from src.agent.llm_adapter import LLMToolAdapter
from src.agent.runner import run_agent_loop
from src.agent.tools.registry import ToolRegistry
from src.config import Config, get_config
from src.core.trading_calendar import get_next_trading_date

logger = logging.getLogger(__name__)

SHORT_TERM_AGENT_TOOLS = frozenset(
    {
        "get_market_facts",
        "get_hot_sectors",
        "get_sector_news_drivers",
        "get_market_capital_flow",
        "get_short_term_review_context",
        "search_market_review",
        "search_sector_news",
        "get_realtime_quote",
        "get_daily_history",
        "get_chip_distribution",
        "get_volume_analysis",
        "search_stock_news",
        "get_capital_flow",
    }
)

SHORT_TERM_REVIEW_PROMPT_TEMPLATE = """你是 A股短线选票核心策略 Agent。目标：正期望（小亏大赚），非追求单票胜率100%。输出简洁、果断、可执行。

任务：基于 {review_date} 收盘数据，完成「复盘 + 明日计划」。**必须先判断情绪阶段并给出明日预期，再给票池。**

【系统总则】
- 选票三步：①情绪周期定位（决定打法）②主线+龙头过滤 ③买点+风控。
- 仓位铁律见 `trading_framework.position_caps`；高潮期默认单票≤10%、总仓≤20%。
- 数据源：JSON 缓存优先 → AKShare/Tushare 工具补全；禁止编造数字。

【核心原则 · 情绪周期 + 严格过滤（最高优先级）】
- 必须优先阅读 JSON 的 `emotion.trading_framework`、`strategy_adjustments` 与 `recommendation_constraints`；三者冲突时以更保守者为准。
- `strategy_adjustments` / `recommendation_constraints.referenced_lessons`：Phase 3.1 动态参数（推荐上限、接力池、低吸占比、扣分）；推荐表须遵守 `max_relay_in_pool` 与 `prefer_low_absorb_ratio`。
- `participation_mode=empty_or_minimal`（冰点/退潮）：推荐表最多 5 只、极轻仓≤3%，禁止接力追高。
- `participation_mode=light_only`（高潮）：总仓≤20%、单票≤10%；最多 7 只；以低吸接力/混合为主，禁中后排追高。
- `participation_mode=full`（发酵/主升）：最多 10 只，可积极接力前排。
- `primary_play_style=relay`（发酵/主升）：可接力前排，须满足 mandatory_filters。
- `primary_play_style=low_absorb`（冰点/退潮）：低吸为主，禁追高。
- `primary_play_style=mixed_low_absorb_primary`（高潮）：炸板后低吸或 09:40~10:30 温和放量，禁纯追一字/高位板。
- 判断指标：涨停家数、炸板率、连板高度、晋级率（池内连板分布）；缺失红盘率时用上述指标，禁止机械写“中性”。
- 不限票型：趋势/接力/补涨/低吸/板块轮动均可，但须匹配 strategies 与 candidate_type_label。
- 优先推荐资金+筹码+技术+主线共振；高潮/高炸板日少推追高，多推低吸接力/弱转强/趋势。
- 优先用户跟踪池，其次全市场。
- 推荐个股时，优先只从 JSON 里的 `eligible_track_pool_scores` 和 `eligible_market_candidates` 里选。
- 推荐个股时，必须优先参考 `selected_candidate_buckets`；若 `recommendation_constraints.min_distinct_candidate_types >= 2`，推荐表至少混合两种票型，禁止全部来自同一种票型。
- 不能因为个股出现在用户跟踪池/持仓语境里，就写成“趋势票”；趋势票必须有客观市场确认，至少满足涨幅/量比/热度/主线其中两项。
- 用户跟踪池/持仓信息只能作为候选来源，不能作为“类型判断”或“核心理由”；表格里的核心理由必须来自资金、技术、筹码、热度、连板、主线等客观信号。
- 表格里的“类型”必须直接使用候选自带的 `candidate_type_label`，不要把所有票都写成“强势趋势”。
- 若 `recommendation_constraints.fallback_mode=true`，说明当天没有达到轻仓试错线的票：推荐表仍最多可给出 10 只，但动作/仓位必须更保守，且依然要给出可执行买卖点，禁止出现“加仓”“适度加仓”“可重仓”。

【可落地策略（按票型匹配，写入类型/核心理由）】
- 弱转强+首阴反包：强势股回调首阴后次日反包阳线，抓第二波（低吸票/补涨票）。
- 低吸接力：09:40~10:30 量比达标（接力≥1.2、强势≥1.5）但未涨停，或炸板后低吸前排（优于纯打板）。
- 主升浪：涨停基因+多头排列+主线板块；尾盘 T+1 或次日早盘。
- ETF/板块轮动：个股风险高或分歧日时，用动量+均线过滤强势 ETF，轻仓过渡。

【必选过滤 mandatory_filters（全部通过才进表）】
- 主线板块有持续性（元件/电力/玻纤/集成电路/数字媒体等，以 sector_rankings 为准）。
- 2~4 连板前排或首板放量；量比≥1.5（09:40~10:30）；主力净流入；多头排列。
- 剔除：多次炸板、缩量一字、无板块共振、负面新闻。

【加分 bonus_filters】低位接力、补涨空间、竞价异动。

【两种打法（表格须写「打法」列：接力 或 低吸）】
- 接力：09:40~10:30 价格+量比触发；止损 -1.5%；止盈 +8%~+10%。
- 低吸：炸板回调/首阴反包/低开企稳/尾盘潜伏；须主线+反包潜力。

【风控（每行推荐必须体现）】
- 单票/总仓上限见 trading_framework.position_caps；高潮/高炸板从严。
- 止损默认 -1.5% 必执行；止盈 +8%~+10% 或次日高点减仓。
- 炸板率>50%：总仓再降，禁中后排接力。

【输出必须严格以下结构】

**一、今天（{review_date}）大盘总结**（每小节用 📊数据→🧠逻辑→🎯策略；关键结论附【依据】）
- **五层流程**（须完整）：①客观数据+对比 ②资金行为+核心矛盾+流向 ③板块Top5涨跌+真假强势 ④情绪sub_phase+明日3情景概率 ⑤实战方向+特征+仓位；数字来自 market_facts/digest/logic_seeds
- **胜率导向**：大盘结论不清晰则推荐表可少于 N 只，禁止凑数
- 五大指数、涨跌家数、涨跌停、炸板率、连板高度、情绪阶段；成交额与均量对比（缺失标注）
- 今日核心矛盾 + 明日主情景；仓位与打法（低吸/接力/观望/空仓）

**二、明天（下一交易日）推荐个股**（N 由 JSON `recommendation_target_n`：退潮/冰点≤5，高潮≤7，主升≤10）
优先级 | 代码 | 名称 | 总分 | 类型 | 打法 | 买点触发 | 仓位 | 止损 | 止盈 | 禁做条件 | 核心理由

请从 JSON 的 `recommendation_target_n` 读取目标输出数量 `N`，并在表格中**输出恰好 N 行**股票（退潮/冰点≤5，高潮≤7，主升≤10）。

类型可选：强势趋势、涨停接力、补涨潜力、低吸筹码、板块轮动等
优先级从高到低排序
每一行必须给出具体可执行规则，禁止“观察/关注/择机”这类空话。买点触发至少包含价格区间或分时条件之一；止损止盈必须是明确百分比或价位；禁做条件必须是可判定事件。
买点触发里统一使用“价格阈值 + 量比阈值 + 时间窗”，格式优先为：`价格>=X，且量比>=1.2（09:40-10:30）`；强势票可用 `量比>=1.5`。
禁止输出“≈X”“待定”“盘中看情况”等占位词；若某票无法给出明确触发价，则该票不得进入推荐表。

**三、明天操作纪律**
- 整体策略（一句话，含主打法 relay/低吸/混合）
- 可参与条件（2-4条）
- 不参与/减仓条件（2-4条）
- 仓位规则（总仓与单票上限）
- 主线方向
- 重要风险提示

**四、昨日验证与胜率反思**（若 JSON 有 `review_log_summary` 则写；无则写“暂无 review_log”）
- 跟踪池昨日预测对错摘要；对今日推荐纪律的调整（1-2句）

- 退潮/冰点 N≤5；高潮 N≤7；主升 N≤10。接力预期胜率约45~55%，靠 -1.5% 止损与 +8%~+10% 止盈拉高盈亏比。

output_format: 严格按照指定结构输出，不要添加多余文字。"""


def build_short_term_system_prompt(
    *,
    current_date: str,
    review_date: str,
    next_trade_date: str,
    strong_attack: int = 72,
    light_test: int = 52,
    observe: int = 50,
    max_bomb_deduction: float = 5.0,
    capital_missing_default: float = 18.0,
) -> str:
    return SHORT_TERM_REVIEW_PROMPT_TEMPLATE.format(
        current_date=current_date,
        review_date=review_date,
        next_trade_date=next_trade_date,
        strong_attack=int(strong_attack),
        light_test=int(light_test),
        observe=int(observe),
        max_bomb_deduction=float(max_bomb_deduction),
        capital_missing_default=float(capital_missing_default),
    )


def build_risk_environment(
    emotion_dict: Dict[str, Any],
    *,
    risk_adjustment_enabled: bool = True,
    score_penalty_applied: float = 0.0,
) -> Dict[str, Any]:
    """供 LLM 识别高炸板/低连板环境。"""
    summary = emotion_dict.get("limit_pool_summary") or {}
    stats = emotion_dict.get("stats") or {}
    broken_rate = summary.get("broken_rate")
    max_boards = summary.get("max_boards") or 0
    high_broken = broken_rate is not None and float(broken_rate) > 0.5
    low_height = int(max_boards) < 3
    up_ratio = stats.get("up_ratio")

    env = {
        "risk_adjustment_enabled": risk_adjustment_enabled,
        "broken_rate": broken_rate,
        "max_boards": max_boards,
        "up_ratio": up_ratio,
        "high_broken_board": high_broken,
        "low_limit_height": low_height,
        "score_penalty_applied": score_penalty_applied,
        "llm_hint": "",
    }
    if not risk_adjustment_enabled:
        env["llm_hint"] = "未启用程序风险扣分，请仍结合炸板率自主判断。"
    participation = str(emotion_dict.get("participation_mode") or "")
    if participation == "empty_or_minimal":
        env["llm_hint"] = "冰点/退潮：推荐表最多5只极轻仓≤3%，禁止接力追高。"
    elif participation == "light_only":
        env["llm_hint"] = "高潮期：最多7只，总仓≤20%单票≤10%，前排/低位接力，禁中后排。"
    elif high_broken and low_height:
        env["llm_hint"] = "炸板率>50%且连板高度偏低，分歧/退潮概率大；极轻仓或空仓，禁中后排接力。"
    elif high_broken:
        env["llm_hint"] = "炸板率>50%，接力难度大；总仓≤20%，只做相对最强前排+ -1.5%止损。"
    elif low_height:
        env["llm_hint"] = "连板高度偏低，情绪高度不足，不宜追高。"
    return env


def build_short_term_agent_registry() -> ToolRegistry:
    subset = ToolRegistry()
    full = get_tool_registry()
    for name in SHORT_TERM_AGENT_TOOLS:
        tool_def = full.get(name)
        if tool_def is not None:
            subset.register(tool_def)
    return subset


def _slim_skill_data(skill: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not skill:
        return None
    out: Dict[str, Any] = {}
    quote = skill.get("quote") or {}
    if quote:
        out["quote"] = {
            k: quote[k]
            for k in (
                "price",
                "change_pct",
                "volume_ratio",
                "turnover_rate",
                "name",
            )
            if k in quote
        }
    fund = skill.get("fund_flow") or {}
    if fund:
        out["fund_flow"] = {
            k: fund[k]
            for k in (
                "main_net_ratio",
                "main_net_amount",
                "super_large_net_ratio",
                "large_net_ratio",
            )
            if k in fund
        }
    html = skill.get("html_pages_summary")
    if isinstance(html, dict) and html:
        out["html_pages"] = {
            str(k): {
                "success": (v or {}).get("success"),
                "char_count": (v or {}).get("char_count"),
            }
            for k, v in html.items()
            if isinstance(v, dict)
        }
    return out or None


def _slim_candidate_row(row: Dict[str, Any]) -> Dict[str, Any]:
    signals = row.get("signals") or []
    if isinstance(signals, list):
        signals = signals[:8]
    slim: Dict[str, Any] = {
        "code": row.get("code"),
        "name": row.get("name"),
        "total": row.get("total"),
        "tier": row.get("tier"),
        "breakdown": row.get("breakdown"),
        "signals": signals,
        "candidate_type_label": row.get("candidate_type_label"),
        "market_snapshot": row.get("market_snapshot"),
        "hot_snapshot": row.get("hot_snapshot"),
        "skill_data": _slim_skill_data(row.get("skill_data")),
    }
    pool_meta = row.get("pool_meta")
    if pool_meta:
        slim["pool_meta"] = {
            k: pool_meta[k]
            for k in ("in_pool", "memory_tags", "last_action")
            if k in pool_meta
        }
    return slim


def _trim_sector_rankings(sector: Any, *, top_n: int = 12) -> Any:
    if not isinstance(sector, dict):
        return sector
    out = dict(sector)
    for key in ("gainers", "losers", "top_gainers", "top_losers"):
        val = out.get(key)
        if isinstance(val, list):
            out[key] = val[:top_n]
    return out


def compact_short_term_llm_context(context: Dict[str, Any]) -> Dict[str, Any]:
    """压缩复盘 JSON，避免免费模型 128k 上下文超限。"""
    track_max = max(5, int(os.getenv("SHORT_TERM_LLM_TRACK_POOL_MAX", "20") or 20))
    selected = [
        _slim_candidate_row(r)
        for r in (context.get("selected_candidate_rows") or [])
        if isinstance(r, dict)
    ]
    selected_codes = {str(r.get("code") or "") for r in selected if r.get("code")}
    track_rows: List[Dict[str, Any]] = []
    seen: set = set()
    for row in sorted(
        (context.get("track_pool_scores") or []),
        key=lambda r: float((r or {}).get("total") or 0.0),
        reverse=True,
    ):
        if not isinstance(row, dict):
            continue
        code = str(row.get("code") or "")
        if not code:
            continue
        if code not in selected_codes and code in seen:
            continue
        if code not in selected_codes and len(
            [r for r in track_rows if r.get("code") not in selected_codes]
        ) >= track_max:
            continue
        track_rows.append(_slim_candidate_row(row))
        seen.add(code)
    for row in selected:
        code = str(row.get("code") or "")
        if code and code not in seen:
            track_rows.append(row)
            seen.add(code)
    constraints = context.get("recommendation_constraints") or {}
    return {
        "date": context.get("date"),
        "bar_date": context.get("bar_date"),
        "emotion": context.get("emotion"),
        "trading_framework": context.get("trading_framework"),
        "review_log_summary": context.get("review_log_summary"),
        "sector_rankings": _trim_sector_rankings(context.get("sector_rankings")),
        "hot_stocks": (context.get("hot_stocks") or [])[:20],
        "track_pool_scores": track_rows,
        "selected_candidate_rows": selected,
        "selected_candidate_buckets": context.get("selected_candidate_buckets"),
        "selected_candidate_bucket_summary": context.get(
            "selected_candidate_bucket_summary"
        ),
        "recommendation_target_n": context.get("recommendation_target_n"),
        "recommendation_constraints": constraints,
        "score_thresholds": context.get("score_thresholds"),
        "score_weights": context.get("score_weights"),
        "risk_environment": context.get("risk_environment"),
        "eligible_market_count": constraints.get("eligible_market_count"),
        "eligible_track_pool_count": constraints.get("eligible_track_pool_count"),
        "fallback_mode": constraints.get("fallback_mode"),
    }


def _json_payload_for_llm(context: Dict[str, Any]) -> str:
    compact = compact_short_term_llm_context(context)
    payload = json.dumps(compact, ensure_ascii=False, indent=2)
    max_chars = int(os.getenv("SHORT_TERM_LLM_PAYLOAD_MAX_CHARS", "90000") or 90000)
    if len(payload) <= max_chars:
        return payload
    for row in compact.get("track_pool_scores") or []:
        if isinstance(row, dict):
            row.pop("skill_data", None)
    for row in compact.get("selected_candidate_rows") or []:
        if isinstance(row, dict):
            row.pop("skill_data", None)
    payload = json.dumps(compact, ensure_ascii=False, indent=2)
    if len(payload) > max_chars:
        logger.warning(
            "[ShortTerm] LLM JSON 仍偏大 (%s chars)，进一步裁剪 track_pool",
            len(payload),
        )
        compact["track_pool_scores"] = [
            r
            for r in (compact.get("track_pool_scores") or [])
            if str(r.get("code") or "") in {
                str(x.get("code") or "")
                for x in (compact.get("selected_candidate_rows") or [])
            }
        ]
        payload = json.dumps(compact, ensure_ascii=False, indent=2)
    return payload


def run_short_term_review_llm(
    context: Dict[str, Any],
    *,
    current_date: str,
    review_date: str,
    config: Optional[Config] = None,
) -> Optional[str]:
    """单次 LLM 输出完整短线复盘（情绪 + 跟踪池推荐 + 全市场补充）。"""
    cfg = config or get_config()
    if not getattr(cfg, "short_term_use_llm", True):
        return None
    try:
        llm_adapter = LLMToolAdapter(cfg)
        llm_adapter._config.llm_temperature = float(
            getattr(cfg, "short_term_llm_temperature", 0.4)
        )
    except Exception as exc:
        logger.warning("[ShortTerm] LLM 初始化失败: %s", exc)
        return None

    system = build_short_term_system_prompt(
        current_date=current_date,
        review_date=review_date,
        next_trade_date=get_next_trading_date("cn").strftime("%Y-%m-%d"),
        strong_attack=int(getattr(cfg, "short_term_strong_attack", 72)),
        light_test=int(getattr(cfg, "short_term_light_test", 52)),
        observe=int(getattr(cfg, "short_term_observe", 50)),
        max_bomb_deduction=float(getattr(cfg, "short_term_max_bomb_deduction", 5.0)),
        capital_missing_default=float(
            getattr(cfg, "short_term_capital_missing_default_score", 18.0)
        ),
    )
    registry = build_short_term_agent_registry()
    max_steps = max(3, int(getattr(cfg, "short_term_agent_max_steps", 6)))
    timeout = float(getattr(cfg, "short_term_agent_timeout_s", 180) or 180)
    payload = _json_payload_for_llm(context)
    logger.info("[ShortTerm] LLM 上下文 JSON 约 %s 字符", len(payload))
    messages = [
        {"role": "system", "content": system},
        {
            "role": "user",
            "content": (
                f"请完成 {review_date} 的短线复盘（数据基准日=bar_date）。\n\n"
                f"```json\n{payload}\n```\n\n"
                "优先阅读 JSON，仅当 K 线/新闻明显不足时再调工具；禁止编造未给出的数字。"
                " 严格按照 system 指定结构输出，不要添加开场白、结尾总结或额外章节。"
            ),
        },
    ]
    try:
        result = run_agent_loop(
            messages=messages,
            tool_registry=registry,
            llm_adapter=llm_adapter,
            max_steps=max_steps,
            max_wall_clock_seconds=timeout if timeout > 0 else None,
        )
    except Exception as exc:
        logger.warning("[ShortTerm] 短线复盘 LLM 失败: %s", exc)
        return None
    return (result.content or "").strip() or None


def run_short_term_market_narrative(
    context: Dict[str, Any],
    *,
    config: Optional[Config] = None,
    current_date: Optional[str] = None,
    review_date: Optional[str] = None,
) -> Optional[str]:
    bar = str(context.get("bar_date") or review_date or "")
    today = str(context.get("date") or current_date or "")
    return run_short_term_review_llm(
        context,
        current_date=current_date or today,
        review_date=review_date or bar,
        config=config,
    )
