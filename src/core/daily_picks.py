# -*- coding: utf-8 -*-
"""每日选股报告生成与落盘（双表：保守推荐 + 强势观察）。"""

from __future__ import annotations

import logging
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, List, Optional, Sequence, Tuple

from src.config import Config, get_config
from src.services.daily_picks_history import (
    format_history_summary_lines,
    get_previous_pick_codes,
    save_history_entry,
)
from src.core.trading_calendar import get_next_trading_date
from src.services.daily_picks_regime import resolve_daily_picks_runtime
from src.services.daily_picks_filters import build_daily_picks_filter_context
from src.services.daily_stock_selector import (
    DailyPickCandidate,
    DailyPicksDualResult,
    run_dual_daily_selection,
    run_daily_selection,
    take_top_picks,
)
from src.services.daily_picks_llm import (
    is_daily_picks_llm_enabled,
    run_daily_picks_llm_cross_check,
)

logger = logging.getLogger(__name__)

_CN_TZ = timezone(timedelta(hours=8))


def get_next_trading_date_str() -> str:
    return get_next_trading_date("cn").strftime("%Y-%m-%d")


def _tomorrow_playbook_section(
    picks: Sequence[DailyPickCandidate],
    momentum_picks: Optional[Sequence[DailyPickCandidate]] = None,
) -> List[str]:
    """逐只翌日开盘细则（相对昨收跳空）。"""
    blocks: List[str] = []
    for p in picks:
        if getattr(p, "tomorrow_plan_detail", ""):
            blocks.append(p.tomorrow_plan_detail)
    for p in momentum_picks or []:
        if getattr(p, "tomorrow_plan_detail", ""):
            blocks.append(p.tomorrow_plan_detail)
    if not blocks:
        return []
    return [
        "### 三、明日开盘操作细则（逐只）",
        "",
        "> 跳空% = (开盘价 − 昨收) / 昨收 × 100。未达「可买」区间则**当日不交易**。",
        "",
        *blocks,
    ]


def _table_section(
    title: str,
    picks: Sequence[DailyPickCandidate],
    *,
    date_str: str,
    empty_hint: str,
    momentum: bool = False,
) -> List[str]:
    lines = [f"### {title}", ""]
    if not picks:
        lines.append(empty_hint)
        lines.append("")
        return lines

    if momentum:
        lines.extend(
            [
                "> **强势观察**：当日大涨/高乖离标的的翌日**分歧买点**，须按表中跳空阈值执行，禁止空泛「观察」。",
                "",
                "| 序 | 代码 | 名称 | 今日涨跌 | 乖离MA5 | 量比 | 技术分 | 换手 | 明日操作（昨收%） | 逻辑摘要 | 风险 |",
                "|---|------|------|----------|---------|------|--------|------|-------------------|----------|------|",
            ]
        )
        for idx, pick in enumerate(picks, 1):
            lines.append(pick.to_momentum_markdown_row(idx))
    else:
        lines.extend(
            [
                "> **保守推荐**：多头排列 + 低乖离 + 买入信号 + 宏观过滤，面向低吸/回踩。",
                "",
                "| 序 | 代码 | 名称 | 综合分 | 技术分 | 信号 | 乖离MA5 | 量比 | 今日涨跌 | 5日主力净流入 | 理由摘要 | 风险 | 明日操作（昨收%） | 止损 |",
                "|---|------|------|--------|--------|------|---------|------|----------|---------------|----------|------|-------------------|------|",
            ]
        )
        for idx, pick in enumerate(picks, 1):
            lines.append(pick.to_markdown_row(idx))
    lines.append("")
    return lines


def build_daily_picks_markdown(
    picks: Sequence[DailyPickCandidate],
    *,
    date_str: Optional[str] = None,
    universe_note: str = "",
    empty_note: str = "",
    global_note: str = "",
    momentum_picks: Optional[Sequence[DailyPickCandidate]] = None,
    dual_stats: str = "",
) -> str:
    """生成面向下一交易日的双表 Markdown。"""
    date_str = date_str or get_next_trading_date_str()
    dual = momentum_picks is not None

    lines = [
        f"## {date_str} 明日选股（双表：保守 + 强势观察）",
        "",
        "> **风险提示**：基于最近已收盘 K 线 + 外围指数，不构成投资建议。"
        " 保守表纪律优先；强势表仅跟踪当日主线，**严禁开盘追涨**。",
        "",
    ]
    if global_note:
        lines.append("### 交易日与外围环境")
        lines.append("")
        lines.append(global_note)
        lines.append("")
    if universe_note:
        lines.append(universe_note)
        lines.append("")
    if dual_stats:
        lines.append(dual_stats)
        lines.append("")

    lines.extend(
        _table_section(
            "一、保守推荐（Winrate）",
            picks,
            date_str=date_str,
            empty_hint=(
                f"面向 {date_str} 无标的通过保守纪律（多头+低乖离+信号+板块/资金）。"
                " 可查看下方强势观察表。"
            ),
            momentum=False,
        )
    )
    if dual:
        lines.extend(
            _table_section(
                "二、强势观察（Momentum）",
                momentum_picks or [],
                date_str=date_str,
                empty_hint="今日无标的达到强势观察阈值（涨幅≥5% 或乖离≥5%）。",
                momentum=True,
            )
        )

    playbook = _tomorrow_playbook_section(picks, momentum_picks if dual else None)
    if playbook:
        lines.extend(playbook)

    if not picks and not (momentum_picks or []):
        lines.append(
            empty_note
            or f"面向 {date_str} 双表均为空，建议观望或仅处理已有持仓。"
        )
        return "\n".join(lines)

    lines.extend(
        [
            "### 使用说明",
            "",
            "1. **保守表**：多头排列 + 低乖离；表中「明日操作」给出相对**昨收**的低开不买/可买/超预期/禁追阈值。",
            "2. **强势表**：仅昨强股的**分歧低吸**预案；高开超过禁追线一律不做。",
            "3. 第三节「逐只细则」为完整开盘纪律；勿仅写「观察」而不交易。",
            "4. 单票仓位建议 ≤ 总资金 1–2%；弱市缩小可买区间、收紧止损。",
            "5. 可选 `DAILY_PICKS_LLM_ENABLED` 模型复核，不得编造未提供的行情数字。",
            "",
        ]
    )
    return "\n".join(lines)


def _build_report_extras(
    picks: Sequence[DailyPickCandidate],
    filter_ctx: Any,
    *,
    date_str: str,
    momentum_picks: Optional[Sequence[DailyPickCandidate]] = None,
) -> str:
    rt = getattr(filter_ctx, "runtime", None)
    lines = ["", "### 环境与风控", ""]
    lines.append(filter_ctx.summary_line())
    if rt:
        lines.append(f"- 保守表模式: **{rt.mode}** | 预期持仓: **{rt.holding_style}**")
        lines.append(
            f"- 排序权重: 技术 {rt.sort_weight_tech:.0%} / "
            f"资金流 {rt.sort_weight_flow:.0%} / 乖离 {rt.sort_weight_bias:.0%}"
        )
    if momentum_picks is not None:
        lines.append(f"- 强势观察表: **{len(momentum_picks)}** 只（翌日跟踪，非追涨清单）")
    lines.append("- **仓位纪律**: 单票不超过总资金 1–2%；强势表总敞口建议 ≤ 5%")
    if filter_ctx.regime.value == "weak":
        lines.append("- **大盘风险**: 弱市优先保守表；强势表仅作信息参考")
    new_count = sum(1 for p in picks if p.is_new_pick)
    if picks:
        lines.append(f"- 保守表 **{len(picks)}** 只，新晋 **{new_count}** 只")
    lines.extend(["", "### 历史复盘", ""])
    lines.extend(format_history_summary_lines())
    try:
        from src.services.daily_picks_validation import format_latest_outcome_detail_lines

        lines.extend(format_latest_outcome_detail_lines())
    except Exception:
        pass
    lines.append("")
    return "\n".join(lines)


def _append_llm_cross_check(
    *,
    picks: Sequence[DailyPickCandidate],
    momentum_picks: Optional[Sequence[DailyPickCandidate]],
    filter_ctx: Any,
    config: Config,
    analyzer: Any,
    global_note: str,
    dual_stats: str,
    date_str: str,
    dual_winrate_pool: Optional[Sequence[DailyPickCandidate]] = None,
    dual_momentum_pool: Optional[Sequence[DailyPickCandidate]] = None,
) -> str:
    """规则表展示用 picks；交叉复核优先用更宽的规则通过池。"""
    if not is_daily_picks_llm_enabled(config):
        return ""
    win_pool = list(dual_winrate_pool if dual_winrate_pool is not None else picks)
    mom_pool = list(
        dual_momentum_pool if dual_momentum_pool is not None else (momentum_picks or [])
    )
    result = run_daily_picks_llm_cross_check(
        winrate_picks=win_pool,
        momentum_picks=mom_pool,
        filter_ctx=filter_ctx,
        global_note=global_note,
        dual_stats=dual_stats,
        date_str=date_str,
        analyzer=analyzer,
        config=config,
    )
    if result.used_llm:
        logger.info("[每日选股] 模型交叉复核完成")
    elif result.markdown:
        logger.info("[每日选股] 模型交叉复核降级: %s", result.fallback_reason)
    return result.markdown


def run_daily_picks(
    config: Optional[Config] = None,
    *,
    analyzer: Any = None,
    top_n: Optional[int] = None,
) -> Tuple[str, str]:
    """运行选股并返回 (Markdown 正文, 目标交易日 YYYY-MM-DD)。"""
    cfg = config or get_config()
    if getattr(cfg, "daily_picks_auto_validate", True):
        try:
            from src.services.daily_picks_validation import validate_pending_daily_picks

            n = validate_pending_daily_picks()
            if n:
                logger.info("[每日选股] 自动次日验证完成: %d 个交易日", n)
        except Exception as exc:
            logger.warning("[每日选股] 自动次日验证失败（不阻断选股）: %s", exc)

    filter_ctx = build_daily_picks_filter_context(cfg)
    gctx = getattr(filter_ctx, "global_ctx", None)
    date_str = (
        gctx.target_trade_date_str
        if gctx is not None
        else get_next_trading_date_str()
    )
    prev_codes = set(get_previous_pick_codes(date_str))
    global_note = gctx.format_overseas_section() if gctx is not None else ""

    momentum_picks: Optional[List[DailyPickCandidate]] = None
    dual_stats = ""
    dual_winrate_pool: Optional[List[DailyPickCandidate]] = None
    dual_momentum_pool: Optional[List[DailyPickCandidate]] = None

    if getattr(cfg, "daily_picks_dual_table", True):
        dual: DailyPicksDualResult = run_dual_daily_selection(
            cfg,
            filter_ctx=filter_ctx,
            previous_codes=prev_codes,
        )
        filter_ctx = dual.filter_ctx
        rt = filter_ctx.runtime or resolve_daily_picks_runtime(cfg)
        top_n = top_n if top_n is not None else rt.top_n
        mom_n = int(getattr(cfg, "daily_picks_momentum_top_n", 6))
        dual_winrate_pool = list(dual.winrate)
        dual_momentum_pool = list(dual.momentum)
        picks = take_top_picks(dual.winrate, top_n)
        momentum_picks = take_top_picks(dual.momentum, mom_n)
        dual_stats = (
            f"- 扫描统计: 保守表通过 **{dual.winrate_passed}** 只 → 展示 **{len(picks)}**；"
            f"强势观察通过 **{dual.momentum_passed}** 只 → 展示 **{len(momentum_picks)}**。"
        )
    else:
        all_candidates, filter_ctx = run_daily_selection(
            cfg,
            filter_ctx=filter_ctx,
            previous_codes=prev_codes,
        )
        rt = filter_ctx.runtime or resolve_daily_picks_runtime(cfg)
        top_n = top_n if top_n is not None else rt.top_n
        dual_winrate_pool = list(all_candidates)
        picks = take_top_picks(all_candidates, top_n)

    universe_note = (
        f"- 候选池模式: `{getattr(cfg, 'daily_picks_universe_mode', 'hybrid')}`；"
        f"{filter_ctx.summary_line()}"
    )
    body = build_daily_picks_markdown(
        picks,
        date_str=date_str,
        universe_note=universe_note,
        global_note=global_note,
        momentum_picks=momentum_picks,
        dual_stats=dual_stats,
    )
    body += _append_llm_cross_check(
        picks=picks,
        momentum_picks=momentum_picks,
        filter_ctx=filter_ctx,
        config=cfg,
        analyzer=analyzer,
        global_note=global_note,
        dual_stats=dual_stats,
        date_str=date_str,
        dual_winrate_pool=dual_winrate_pool,
        dual_momentum_pool=dual_momentum_pool,
    )
    body += _build_report_extras(
        picks,
        filter_ctx,
        date_str=date_str,
        momentum_picks=momentum_picks,
    )

    rt = filter_ctx.runtime or resolve_daily_picks_runtime(cfg)
    win_records = [
        {
            "code": p.code,
            "name": p.name,
            "composite_score": p.composite_score,
            "signal_score": p.signal_score,
            "inflow_5d": p.inflow_5d,
            "track": p.pick_track,
            "ref_close": p.ref_close,
            "today_change_pct": p.today_change_pct,
        }
        for p in picks
    ]
    mom_records = [
        {
            "code": p.code,
            "name": p.name,
            "composite_score": p.composite_score,
            "signal_score": p.signal_score,
            "inflow_5d": p.inflow_5d,
            "track": "momentum",
            "ref_close": p.ref_close,
            "today_change_pct": p.today_change_pct,
        }
        for p in (momentum_picks or [])
    ]
    save_history_entry(
        date_str=date_str,
        mode=rt.mode,
        regime=filter_ctx.regime.value,
        market_note=filter_ctx.market_note,
        picks=win_records,
        momentum_picks=mom_records or None,
    )
    if getattr(cfg, "stock_memory_auto_add_from_picks", True):
        try:
            from src.services.stock_memory import sync_track_pool_after_daily_picks

            added = sync_track_pool_after_daily_picks(win_records, mom_records, config=cfg)
            if added:
                logger.info("[每日选股] 已自动加入跟踪池 %d 只", added)
        except Exception as exc:
            logger.warning("[每日选股] 跟踪池入池失败（不影响选股）: %s", exc)
    return body, date_str


def save_daily_picks_report(
    content: str,
    *,
    date_str: Optional[str] = None,
) -> Path:
    """写入 reports/daily_picks_YYYYMMDD.md，并追加到当日 report_*.md（若存在）。"""
    date_str = date_str or get_next_trading_date_str()
    suffix = date_str.replace("-", "")

    reports_dir = Path(__file__).resolve().parents[2] / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)

    picks_path = reports_dir / f"daily_picks_{suffix}.md"
    picks_path.write_text(content, encoding="utf-8")
    logger.info("[每日选股] 已保存 %s", picks_path)

    aggregate_path = reports_dir / f"report_{suffix}.md"
    if aggregate_path.exists():
        existing = aggregate_path.read_text(encoding="utf-8")
        marker = "## 明日"
        if marker not in existing:
            separator = "\n\n---\n\n"
            aggregate_path.write_text(
                existing.rstrip() + separator + content + "\n",
                encoding="utf-8",
            )
            logger.info("[每日选股] 已追加到 %s", aggregate_path)

    return picks_path


def append_daily_picks_if_enabled(
    config: Optional[Config] = None,
    *,
    analyzer: Any = None,
) -> Optional[str]:
    """配置开启时运行选股并落盘；返回 Markdown 或 None。"""
    cfg = config or get_config()
    if not getattr(cfg, "daily_picks_enabled", False):
        return None
    content, date_str = run_daily_picks(cfg, analyzer=analyzer)
    save_daily_picks_report(content, date_str=date_str)
    return content
