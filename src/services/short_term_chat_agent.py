# -*- coding: utf-8 -*-
"""Web 短线对话 Agent：多轮记忆 + 本地数据快照 + 免费模型通道。"""

from __future__ import annotations

import json
import logging
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from src.agent.llm_adapter import LLMToolAdapter
from src.agent.runner import RunLoopResult, run_agent_loop
from src.config import Config, get_config
from src.services.short_term_agent import build_short_term_agent_registry
from src.core.core_analysis_prompt import (
    HOT_MONEY_SELECTION_MANDATE_ZH,
    MARKET_WIN_RATE_CORE_PRINCIPLES_ZH,
    build_market_only_review_addon,
    build_market_only_text_user_addon,
    build_market_query_user_addon,
    build_practice_append_default_user_message,
    build_practice_append_system_addon,
    build_practice_append_user_addon,
    build_practice_lite_default_user_message,
    build_practice_lite_system_prompt,
    build_practice_lite_user_addon,
    is_market_analysis_query,
    is_market_review_only_query,
    is_practice_recommendation_query,
)
from src.services.short_term_chat_context import (
    build_short_term_chat_memory_snapshot,
    ensure_short_term_market_cache,
)
from src.services.analysis_run_diagnostics import AnalysisRunDiagnostics, ths_news_store_status

logger = logging.getLogger(__name__)

SESSION_PREFIX = "st-agent:"

SHORT_TERM_CHAT_SYSTEM_BASE = (
    """你是 DSA **短线交易助手**（A股情绪周期 + 打板/低吸）。

"""
    + MARKET_WIN_RATE_CORE_PRINCIPLES_ZH
    + HOT_MONEY_SELECTION_MANDATE_ZH
    + """
## 能力
- 解读【本地数据快照】与对话历史；分析**大盘、板块、个股**均须遵循下方「核心分析框架」。
- **大盘分析第一步（强制）**：依次调用 `get_market_facts` → `get_hot_sectors` → `get_market_capital_flow` → `get_sector_news_drivers`；缺新闻再 `search_sector_news`。
- 极致复盘按**八节**输出（客观→资金→板块→情景→决策→仓位→风险→依据）；每结论须**因为…所以…**。
- **大盘数字只许来自上述 a-stock 工具或注入的 market_facts**；指数只用 `status=ok` 的 `current` 或 `period_returns.last_close`；**日涨跌幅只用 `change_pct`（= vs_prev_day_pct）**，禁止把 `vs_5d_pct` 填成日涨幅；**严禁** `get_daily_history('000001')`（会误取平安银行 ~10 元，不是上证 ~4000 点）。

## 纪律
- 情绪阶段优先：冰点/退潮偏防守（推荐上限约5只），高潮约7只，主升约10只。
- 止损 -1.5%、止盈 +8%~+10%；炸板率高时禁中后排接力追高。
- 胜率表按 **eval_date（验证交易日）** 理解：ST 行为「基准日报告 → 下一交易日验证」。
- 【策略知识库】`strategy_knowledge.json`；【动态策略参数】`active_strategy` / `adjustment_history_recent` — 引用时带 rule_id、lesson_date。

"""
)

SHORT_TERM_CHAT_SYSTEM_TAIL = """
## 助手专用说明
- **主力实战工具**；禁止抄 `short_term_review_*.md` 及任何 CLI 票池。
- 大盘：第二节「资金轮动与跷跷板」须写透主力/北向/游资、流出→流入、抽血因果、资金真实意图、今日最大矛盾。
- **极致复盘（仅大盘）**：八节完整；第五节含外部观点对照；禁止单票/价位/个股名；成交额只用 total_amount。
- 次日推荐任务：**三、次日实战推荐** ≥3 方向，每方向 2 票，≥2 打法；买点须含时间窗+价格+量比+形态。
- 禁止工具函数名；依据仅在文末「依据说明」。
- 风控：总仓≤5~8%、单票≤3%（仅次日推荐任务）、止损-1.5%、止盈+8%~+10%。
"""


def build_short_term_chat_system(
    *,
    ultimate: bool = True,
    market_only: bool = False,
    market_text_only: bool = False,
    practice_lite: bool = False,
    practice_append_only: bool = False,
) -> str:
    from src.core.core_analysis_prompt import (
        EXECUTABLE_BUY_POINT_MANDATE_ZH,
        NEXT_DAY_PRACTICE_DIVERSITY_MANDATE_ZH,
        build_assistant_analysis_system_addon,
    )

    base = SHORT_TERM_CHAT_SYSTEM_BASE
    if market_text_only:
        base = base.replace(
            "- 解读【本地数据快照】与对话历史；分析**大盘、板块、个股**均须遵循下方「核心分析框架」。\n"
            "- **大盘分析第一步（强制）**：依次调用 `get_market_facts` → `get_hot_sectors` → "
            "`get_market_capital_flow` → `get_sector_news_drivers`；缺新闻再 `search_sector_news`。\n"
            "- 极致复盘按**八节**输出",
            "- 解读【本地数据快照】与对话历史；分析须遵循下方「核心分析框架」。\n"
            "- **极致复盘（无工具）**：盘面数据已注入 `market_facts` 与外部复盘检索；"
            "**禁止**调用任何工具；直接按**八节**输出",
        )
    tail = SHORT_TERM_CHAT_SYSTEM_TAIL
    if market_only:
        ext_src = (
            "下方「外部复盘检索」块"
            if market_text_only
            else "search_market_review"
        )
        tool_line = (
            "- **禁止任何工具**；数字与板块新闻只许用注入的 market_facts / 外部复盘检索。\n"
            if market_text_only
            else "- 大盘工具链见用户消息；缺步须在第八节说明。\n"
        )
        tail = f"""
## 极致复盘专用（当前会话）
- 只写八节大盘分析；**禁止**次日实战推荐、6 位代码、单票/单只、具体买入价、连板括号内个股名。
- 第一节成交额**必须**用 `market_stats.total_amount`（15000~50000 亿），**禁止** indices.amount_yi。
- 第二节须写 **资金真实意图**；第六节须写 **外部观点对照**（{ext_src}）。
{tool_line}- 决策信号只写板块级阈值（北向/主力/炸板率/板块量比）。
"""
    elif practice_lite:
        return build_practice_lite_system_prompt()
    elif practice_append_only:
        return (
            SHORT_TERM_CHAT_SYSTEM_BASE
            + build_practice_append_system_addon()
            + "\n"
            + EXECUTABLE_BUY_POINT_MANDATE_ZH.strip()
            + "\n\n"
            + NEXT_DAY_PRACTICE_DIVERSITY_MANDATE_ZH.strip()
            + "\n"
            + tail
        )
    return (
        base
        + build_assistant_analysis_system_addon(ultimate=ultimate, market_only=market_only)
        + tail
    )


SHORT_TERM_CHAT_SYSTEM = build_short_term_chat_system(ultimate=True)


@dataclass
class ShortTermChatResult:
    success: bool
    content: str
    session_id: str
    error: Optional[str] = None
    total_steps: int = 0
    archived_report: Optional[str] = None
    archived_market_report: Optional[str] = None
    validation: Optional[Dict[str, Any]] = None


def normalize_session_id(session_id: Optional[str] = None) -> str:
    if not session_id:
        return f"{SESSION_PREFIX}{uuid.uuid4()}"
    sid = session_id.strip()
    if sid.startswith(SESSION_PREFIX):
        return sid
    return f"{SESSION_PREFIX}{sid}"


def _is_market_related(message: str) -> bool:
    return is_market_analysis_query(message)


def _is_market_facts_ready(facts: Any) -> bool:
    """预拉 market_facts 是否足以支撑极致复盘无工具撰写。"""
    if not isinstance(facts, dict):
        return False
    if not str(facts.get("bar_date") or "").strip()[:10]:
        return False
    stats = facts.get("market_stats") or {}
    if stats.get("total_amount") is None and stats.get("up_count") is None:
        return False
    indices = facts.get("indices")
    emotion = facts.get("emotion") or {}
    if not indices and not emotion.get("phase"):
        return False
    sectors = facts.get("sector_top5")
    if not sectors:
        hot = facts.get("hot_sectors")
        if isinstance(hot, dict):
            sectors = hot.get("top")
    return bool(sectors)


def _build_market_external_review_block(
    bar_date: str,
    *,
    timeout_s: float = 45.0,
) -> str:
    """预拉外部复盘（脱离 Agent 工具批，避免 step1 并行超时）。"""
    bd = (bar_date or "").strip()[:10]
    if not bd:
        return ""
    try:
        from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError

        from src.agent.tools.review_tools import _handle_search_market_review

        with ThreadPoolExecutor(max_workers=1) as pool:
            fut = pool.submit(_handle_search_market_review, bar_date=bd, max_results=5)
            data = fut.result(timeout=max(5.0, float(timeout_s)))
    except FuturesTimeoutError:
        return (
            f"【外部复盘检索 · {bd}】检索超时（>{int(timeout_s)}s）。"
            "第六节须写明检索超时，禁止编造标题。\n\n"
        )
    except Exception as exc:
        logger.debug("[ShortTermChat] 外部复盘预拉失败: %s", exc)
        return (
            f"【外部复盘检索 · {bd}】未获取（{exc}）。"
            "第六节须写明检索失败，禁止编造标题。\n\n"
        )

    if not isinstance(data, dict):
        return f"【外部复盘检索 · {bd}】无结构化结果。\n\n"

    status = str(data.get("status") or "")
    if status != "ok":
        err = str(data.get("error") or status or "empty")
        return (
            f"【外部复盘检索 · {bd}】status={status}；error={err}。"
            "第六节须写检索状态，禁止编造公众号标题。\n\n"
        )

    articles = data.get("articles") or []
    lines = [f"【外部复盘检索 · {bd}】共 {len(articles)} 篇（供第六节对照，禁止当唯一真源）"]
    for art in articles[:5]:
        if not isinstance(art, dict):
            continue
        title = str(art.get("title") or "").strip()
        snippet = str(art.get("snippet") or art.get("summary") or "").strip()[:240]
        if title:
            lines.append(f"- {title}" + (f"：{snippet}" if snippet else ""))
    return "\n".join(lines) + "\n\n"


def _market_facts_block(snapshot: Dict[str, Any], *, market_only: bool = False) -> str:
    facts = snapshot.get("market_facts")
    if not facts:
        return (
            "【⚠️ market_facts 缺失】极致复盘会自动预拉大盘缓存；若仍缺失请检查网络或稍后重试。"
            "（CLI 亦可 `python main.py --short-term-fetch-market`）。\n\n"
        )
    banner = ""
    if market_only:
        stats = facts.get("market_stats") or {}
        turnover = facts.get("turnover") or {}
        total_amt = (
            stats.get("total_amount")
            or turnover.get("total_market_amount_yi")
            or (facts.get("amount_metrics") or {}).get("today_total_amount_yi")
        )
        if total_amt is not None:
            banner = (
                f"【写第一节前必读 · 全市场成交额】**{total_amt} 亿元**"
                f"（来源 market_stats.total_amount；禁止改用 indices.amount_yi）\n\n"
            )
    payload = json.dumps(facts, ensure_ascii=False, indent=2)
    return (
        banner
        + "【⚠️ 大盘事实包 market_facts（分析大盘/指数时必须只用此数据，"
        "禁止 get_daily_history(000001)）】\n"
        f"```json\n{payload}\n```\n\n"
    )


def _compact_picker_for_prompt(
    picker: Dict[str, Any],
    *,
    practice_append_only: bool = False,
    practice_lite: bool = False,
) -> Dict[str, Any]:
    """压缩选股上下文，避免注入重复大块 JSON 导致超时。"""
    if not isinstance(picker, dict):
        return {}
    compact = dict(picker)

    # 这些内容会以独立 markdown 表格再次注入，避免在 JSON 中重复。
    compact.pop("signal_day_stock_dossiers", None)
    compact.pop("signal_day_limit_pool", None)
    compact.pop("name_map", None)

    def _trim_rows(key: str, max_len: int, keep_fields: Optional[List[str]] = None) -> None:
        rows = compact.get(key)
        if not isinstance(rows, list):
            return
        slim_rows: List[Any] = []
        for row in rows[:max_len]:
            if isinstance(row, dict) and keep_fields:
                slim_rows.append({f: row.get(f) for f in keep_fields if row.get(f) is not None})
            else:
                slim_rows.append(row)
        compact[key] = slim_rows

    _trim_rows("limit_pool_leaders", 8, ["code", "name", "boards", "industry", "break_count"])
    _trim_rows("board_ladder", 8, ["code", "name", "boards", "industry", "break_count"])
    _trim_rows(
        "trend_candidates",
        12,
        ["code", "name", "change_pct", "rank", "industry", "is_non_limit_trend"],
    )
    _trim_rows("logic_seeds", 8)
    _trim_rows("capital_rotation_seeds", 6)
    _trim_rows("sector_top5", 5)
    _trim_rows("sector_bottom5", 3)
    _trim_rows("news_sector_verdicts", 8)
    _trim_rows("news_hit_codes", 8)
    _trim_rows("news_avoid_codes", 8)

    sector_pairs = compact.get("sector_pairs")
    if isinstance(sector_pairs, list):
        pair_items: List[Dict[str, Any]] = []
        for pair in sector_pairs[:6]:
            if not isinstance(pair, dict):
                continue
            rec = []
            for row in (pair.get("recommended_pair") or [])[:2]:
                if isinstance(row, dict):
                    rec.append(
                        {
                            "code": row.get("code"),
                            "name": row.get("name"),
                            "industry": row.get("industry"),
                            "boards": row.get("boards"),
                            "change_pct": row.get("change_pct"),
                            "is_non_limit_trend": row.get("is_non_limit_trend"),
                            "ref_price": row.get("ref_price"),
                        }
                    )
            pair_items.append(
                {
                    "industry": pair.get("industry"),
                    "recommended_pair": rec,
                    "pick_hint": pair.get("pick_hint"),
                }
            )
        compact["sector_pairs"] = pair_items

    # append/lite 模式只需选股关键字段，进一步去噪。
    if practice_append_only or practice_lite:
        for key in ("assistant_market_archive", "selection_policy", "emotion", "limit_pool_summary"):
            if key not in compact:
                continue
        compact = {
            k: compact.get(k)
            for k in (
                "bar_date",
                "emotion",
                "limit_pool_summary",
                "selection_policy",
                "news_sector_verdicts",
                "news_hit_codes",
                "news_avoid_codes",
                "trend_candidates",
                "sector_pairs",
                "limit_pool_leaders",
                "board_ladder",
                "logic_seeds",
                "capital_rotation_seeds",
                "assistant_market_archive",
            )
            if compact.get(k) is not None
        }
    return compact


def _practice_chat_display_content(
    model_content: str,
    *,
    practice_bar_date: str,
    validation_dict: Optional[Dict[str, Any]] = None,
) -> str:
    """次日推荐：聊天区只展示推荐段 + 质检，不重复粘贴归档八节。"""
    from src.services.short_term_assistant_practice import extract_recommendation_only
    from src.services.short_term_assistant_validate import strip_assistant_qc_footer

    body = strip_assistant_qc_footer(model_content or "").strip()
    reco = extract_recommendation_only(body) or body
    bd_compact = (practice_bar_date or "").replace("-", "")
    lines = [
        f"> 大盘八节已读本地归档 `assistant_market_{bd_compact}.md`，"
        "以下为 **次日推荐段**（完整八节见 reports，不在此重复）。",
        "",
        reco.rstrip(),
    ]
    vr_errors = (validation_dict or {}).get("errors") or []
    warnings = (validation_dict or {}).get("warnings") or []
    if vr_errors or warnings:
        lines.extend(["", "---", "", "⚠️ **产出质检（请人工复核后再实盘）**", ""])
        lines.extend(f"- {e}" for e in vr_errors[:10])
        if warnings:
            lines.append("")
            lines.append("*提示*：" + "；".join(warnings[:4]))
    return "\n".join(lines).strip() + "\n"


def _merge_practice_with_archive_if_needed(
    content: str,
    *,
    practice_append_only: bool,
    bar_date: str,
) -> str:
    if not practice_append_only or not (content or "").strip():
        return content
    from src.services.short_term_assistant_practice import (
        get_assistant_market_body_for_practice,
        merge_practice_with_market_archive,
    )

    archive_body = get_assistant_market_body_for_practice(bar_date, max_chars=0)
    if not archive_body:
        return content
    return merge_practice_with_market_archive(archive_body, content)


def _build_user_message(
    message: str,
    *,
    snapshot: Dict[str, Any],
    is_first_turn: bool,
    deep_market: bool,
    practice_lite: bool = False,
    practice_append_only: bool = False,
    market_archive: Optional[Dict[str, Any]] = None,
    market_text_only: bool = False,
) -> str:
    summary = snapshot.get("summary_line") or ""
    market_only = is_market_review_only_query(message)
    knowledge = str(snapshot.get("strategy_knowledge_summary") or "").strip()
    strategy_dyn = str(snapshot.get("active_strategy_summary") or "").strip()
    knowledge_parts = []
    if strategy_dyn:
        knowledge_parts.append(f"【动态策略参数】\n{strategy_dyn}")
    if knowledge:
        knowledge_parts.append(f"【策略知识库】\n{knowledge}")
    knowledge_block = "\n\n".join(knowledge_parts) + "\n\n" if knowledge_parts else ""

    if practice_lite and market_archive:
        from src.services.short_term_assistant_practice import (
            build_practice_picker_context,
            get_assistant_market_digest_for_practice,
        )

        bar_date = str(
            market_archive.get("bar_date") or snapshot.get("market_bar_date") or ""
        )
        report_path = str(market_archive.get("report_md") or "")
        lite_block = build_practice_lite_user_addon(
            bar_date=bar_date,
            report_path=report_path,
        )
        digest = get_assistant_market_digest_for_practice(bar_date)
        if digest:
            lite_block += f"【极致复盘摘要 · 只读】\n{digest}\n\n"
        picker = build_practice_picker_context(snapshot, market_archive)
        picker_json = json.dumps(
            _compact_picker_for_prompt(
                picker,
                practice_append_only=False,
                practice_lite=True,
            ),
            ensure_ascii=False,
            indent=2,
        )
        lite_block += f"【选股辅助 · 精简 facts】\n```json\n{picker_json}\n```\n\n"
        from src.services.practice_reco_structure import (
            format_limit_pool_prices_for_prompt,
            format_signal_day_limit_pool_table,
            format_signal_day_stock_dossiers,
        )

        pool_block = format_signal_day_limit_pool_table(snapshot)
        if pool_block:
            lite_block += pool_block + "\n\n"
        dossier_block = format_signal_day_stock_dossiers(snapshot)
        if dossier_block:
            lite_block += dossier_block + "\n\n"
        price_block = format_limit_pool_prices_for_prompt(snapshot)
        if price_block:
            lite_block += price_block + "\n\n"
        user_q = build_practice_lite_default_user_message(bar_date=bar_date)
        return f"{knowledge_block}{lite_block}【用户问题】\n{user_q}"

    if practice_append_only and market_archive:
        from src.services.short_term_assistant_practice import (
            build_practice_picker_context,
            format_post_bar_news_for_prompt,
            get_assistant_market_digest_for_practice,
        )

        bar_date = str(
            market_archive.get("bar_date")
            or snapshot.get("effective_trading_date")
            or snapshot.get("market_bar_date")
            or ""
        )
        report_path = str(market_archive.get("report_md") or "")
        append_block = build_practice_append_user_addon(
            bar_date=bar_date,
            report_path=report_path,
        )
        digest = get_assistant_market_digest_for_practice(bar_date, max_chars=4500)
        if digest:
            append_block += f"【极致复盘摘要 · 只读】\n{digest}\n\n"
        overlay = snapshot.get("post_bar_news_overlay")
        if not isinstance(overlay, dict) or not overlay.get("items"):
            from src.services.short_term_assistant_practice import (
                build_post_bar_news_overlay,
            )

            overlay = build_post_bar_news_overlay(
                bar_date, limit=25, refresh=True, snapshot=snapshot
            )
        news_block = format_post_bar_news_for_prompt(
            overlay if isinstance(overlay, dict) else None
        )
        if news_block:
            append_block += news_block + "\n\n"
        picker = build_practice_picker_context(
            snapshot, market_archive, news_overlay=overlay if isinstance(overlay, dict) else None
        )
        picker_json = json.dumps(
            _compact_picker_for_prompt(
                picker,
                practice_append_only=True,
                practice_lite=False,
            ),
            ensure_ascii=False,
            indent=2,
        )
        append_block += f"【选股辅助 · 精简 facts】\n```json\n{picker_json}\n```\n\n"
        from src.services.practice_reco_structure import (
            format_limit_pool_prices_for_prompt,
            format_signal_day_limit_pool_table,
            format_signal_day_stock_dossiers,
        )

        pool_block = format_signal_day_limit_pool_table(snapshot)
        if pool_block:
            append_block += pool_block + "\n\n"
        dossier_block = format_signal_day_stock_dossiers(snapshot)
        if dossier_block:
            append_block += dossier_block + "\n\n"
        price_block = format_limit_pool_prices_for_prompt(snapshot)
        if price_block:
            append_block += price_block + "\n\n"
        append_block += (
            "【执行模式】只写「三、次日实战推荐」；"
            "须按【个股档案】写每只票的 T日走势+理由（勿编造涨跌）；"
            "买点价用【涨停池参考价】表，禁止逐步 get_realtime_quote 占满 Agent 步数；"
            "禁止重写、禁止重复粘贴第一～八节；"
            "须结合【休市期间消息面】（若有）调整方向；写完后由本地 merge 归档八节。\n\n"
        )
        user_q = build_practice_append_default_user_message(bar_date=bar_date)
        return f"{knowledge_block}{append_block}【用户问题】\n{user_q}"

    market_block = ""
    if _is_market_related(message):
        bar_date = str(
            (snapshot.get("market_facts") or {}).get("bar_date")
            or snapshot.get("market_bar_date")
            or snapshot.get("effective_trading_date")
            or ""
        ).strip()[:10]
        if market_only:
            market_block = (
                build_market_only_review_addon(text_only=market_text_only)
                + _market_facts_block(snapshot, market_only=True)
            )
            if market_text_only and bar_date:
                market_block = (
                    build_market_only_text_user_addon(bar_date=bar_date) + market_block
                )
            market_block += (
                "【极致复盘模式】仅写大盘八节；**禁止**「三、次日实战推荐」、"
                "任何个股代码、单票/单只、具体价位。\n\n"
            )
        else:
            market_block = build_market_query_user_addon() + _market_facts_block(snapshot)
            if is_practice_recommendation_query(message):
                market_block += (
                    "【a-stock 工具链 + 次日推荐】须先调用 get_market_facts → get_hot_sectors → "
                    "get_market_capital_flow → get_sector_news_drivers；再写八节 + 三、次日实战推荐。\n\n"
                )
            elif deep_market and not market_text_only:
                market_block += (
                    "【a-stock 工具链】建议调用 get_market_facts → get_hot_sectors → "
                    "get_market_capital_flow → get_sector_news_drivers。\n\n"
                )
    if is_first_turn:
        slim = dict(snapshot)
        slim.pop("review_llm_excerpt", None)
        if is_market_review_only_query(message):
            slim.pop("market_facts", None)
            slim.pop("digest", None)
            for key in ("ths_realtime_headlines", "strategy_knowledge_recent", "data_roots"):
                slim.pop(key, None)
        lr = slim.get("latest_review")
        if isinstance(lr, dict):
            slim["latest_review"] = {
                k: lr.get(k)
                for k in ("bar_date", "report_file", "reference_only", "note")
                if lr.get(k) is not None
            }
        payload = json.dumps(slim, ensure_ascii=False, indent=2)
        if len(payload) > 70000:
            slim.pop("latest_review", None)
            payload = json.dumps(slim, ensure_ascii=False, indent=2)
        return (
            f"{knowledge_block}"
            f"{market_block}"
            f"【本地数据快照】\n```json\n{payload}\n```\n\n"
            f"【用户问题】\n{message.strip()}"
        )
    return (
        f"{knowledge_block}"
        f"{market_block}"
        f"【数据摘要】{summary}\n\n"
        f"【用户问题】\n{message.strip()}"
    )


def _format_chat_failure(
    result: Any,
    *,
    practice_lite: bool = False,
    practice_append_only: bool = False,
    practice_staged: bool = False,
    market_only: bool = False,
) -> str:
    err = str(getattr(result, "error", None) or "").strip()
    low = err.lower()
    steps = int(getattr(result, "total_steps", 0) or 0)

    def _task_hint() -> str:
        if practice_lite or practice_append_only or practice_staged:
            return "次日推荐"
        if market_only:
            return "极致复盘"
        return "大盘分析/次日推荐"

    def _step_suffix() -> str:
        if steps > 0:
            return f"（step={steps}）"
        return ""

    if "产出质检未通过" in err:
        return (
            "⚠️ **次日推荐质检未通过**：推荐段未写入归档，请稍后重试。"
            "若持续失败，请检查 LLM 限流或涨停池数据是否完整。"
        )
    if "rate-limit" in low or "ratelimit" in low:
        return (
            "⚠️ **LLM 限流**：当前 OpenRouter 免费模型请求过于频繁，"
            "请等 1～2 分钟后重试，或在「设置 → LLM 通道」换用其他模型/付费额度。"
        )
    if "exceeded max steps" in low or "hit max steps" in low:
        task_hint = _task_hint()
        quotes = [
            t.get("tool")
            for t in (getattr(result, "tool_calls_log", None) or [])
            if isinstance(t, dict)
        ]
        quote_n = sum(1 for q in quotes if q == "get_realtime_quote")
        detail = (
            f"后端已收到请求，但 Agent 在 step={steps} 用尽步数预算，"
            f"尚未输出最终推荐正文。"
        )
        if quote_n >= 3:
            detail += (
                f" 前 {quote_n} 次都在拉实时行情（get_realtime_quote），"
                "占满步数后没机会写「三、次日实战推荐」。"
            )
        return (
            f"⚠️ **步数用尽**{step_suffix}。{detail}"
            f"请重试；若仍失败可改用更快模型或稍后再试。"
        )
    if "timed out" in low or "超时" in err:
        task_hint = _task_hint()
        step_hint = _step_suffix()
        detail = ""
        if "tool execution" in low or "tool batch" in low:
            detail = (
                "后端已收到请求，但第 1 步并行拉取大盘工具超时（常见原因：东财拥堵或"
                "与后台选股抢接口）。若已开启无工具模式仍失败，请检查 LLM 响应超时。"
            )
        elif "after llm call at step" in low:
            detail = "后端已收到请求，但模型调用阶段超时。"
        elif "llm" in low:
            detail = "后端已收到请求，但模型响应超时。"
        else:
            detail = "后端已收到请求，但处理超时。"
        return (
            f"⚠️ **分析超时**{step_hint}。{detail}"
            f"{task_hint}在免费模型上可能拥堵/限流；请重试或换更快模型。"
        )
    if "all llm models failed" in low:
        if "rate-limit" in low or "429" in err:
            return (
                "⚠️ **LLM 限流**：主模型与备用模型均被限流，"
                "请等 1～2 分钟后重试，或在「设置 → LLM 通道」换用其他模型/付费额度。"
            )
        if "provider not provided" in low:
            return (
                "⚠️ **备用模型配置异常**：备用模型名未匹配 Router 通道，"
                "请检查 LITELLM_FALLBACK_MODELS 是否与 LLM_OPENROUTER_MODELS 一致（短名即可）。"
            )
        return (
            "⚠️ **LLM 全部失败**：请检查 API Key 与模型配置（设置 → LLM 通道），"
            f"详情：{err[:200]}"
        )
    if err:
        task_hint = _task_hint()
        return (
            "⚠️ **模型调用失败**（后端已收到请求）。"
            f"{task_hint}失败详情：{err[:260]}"
        )
    return "⚠️ 模型未返回正文，请检查 LLM 配置或稍后重试。"


def _short_term_max_output_tokens(
    cfg: Config,
    *,
    practice_lite: bool = False,
    market_text_only: bool = False,
) -> int:
    base = int(getattr(cfg, "short_term_agent_max_tokens", 8192) or 8192)
    if practice_lite:
        return min(base, 4096)
    if market_text_only:
        return min(base, 8192)
    return base


def _continue_truncated_market_output(
    *,
    llm_adapter: LLMToolAdapter,
    messages: List[Dict[str, Any]],
    partial_content: str,
    cfg: Config,
    chunk: str = "all",
    progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> str:
    from src.services.short_term_assistant_validate import (
        build_continuation_retry_prompt,
        merge_continued_market_content,
    )

    chunk_labels = {
        "12": "第一、二节（数据 + 资金因果）",
        "34": "第三、四节（板块 + 情绪情景）",
        "5678": "第五节（风险跟踪）",
        "5": "第五节（风险跟踪）",
        "all": "剩余章节",
    }
    cont_messages = list(messages)
    cont_messages.append({"role": "assistant", "content": partial_content})
    cont_messages.append(
        {
            "role": "user",
            "content": build_continuation_retry_prompt(partial_content, chunk=chunk),
        }
    )
    if progress_callback:
        progress_callback(
            {
                "type": "generating",
                "message": f"输出被截断，正在续写{chunk_labels.get(chunk, '剩余章节')}…",
            }
        )
    cont_timeout = min(
        180.0,
        float(getattr(cfg, "short_term_agent_timeout_s", 120) or 120),
    )
    resp = llm_adapter.call_text(
        cont_messages,
        max_tokens=min(_short_term_max_output_tokens(cfg), 4096),
        timeout=cont_timeout,
    )
    tail = (resp.content or "").strip()
    if not tail:
        logger.warning(
            "[ShortTermChat] 截断续写未返回正文 chunk=%s finish=%s",
            chunk,
            resp.finish_reason,
        )
        return partial_content
    merged = merge_continued_market_content(partial_content, tail)
    logger.info(
        "[ShortTermChat] 截断续写 chunk=%s head=%d tail=%d finish=%s",
        chunk,
        len(partial_content),
        len(tail),
        resp.finish_reason,
    )
    return merged


def _write_market_only_staged(
    *,
    llm_adapter: LLMToolAdapter,
    messages: List[Dict[str, Any]],
    cfg: Config,
    progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> str:
    """极致复盘：分三段写五节，避免免费模型单次输出上限。"""
    from src.services.short_term_assistant_validate import build_continuation_retry_prompt

    stages = [
        ("12", "正在撰写：客观数据 + 资金深度因果…"),
        ("34", "正在撰写：板块新闻 + 情绪情景…"),
        ("5678", "正在撰写：决策指向 + 仓位 + 风险 + 依据…"),
    ]
    parts: List[str] = []
    base = list(messages)
    for chunk, label in stages:
        if progress_callback:
            progress_callback({"type": "generating", "message": label})
        stage_messages = base + [
            {
                "role": "user",
                "content": build_continuation_retry_prompt(
                    "\n\n".join(parts) if parts else "（尚无正文）",
                    chunk=chunk,
                ),
            }
        ]
        resp = llm_adapter.call_text(
            stage_messages,
            max_tokens=min(_short_term_max_output_tokens(cfg), 4096),
            timeout=min(120.0, float(getattr(cfg, "short_term_agent_timeout_s", 120) or 120)),
        )
        piece = (resp.content or "").strip()
        if piece:
            parts.append(piece)
            logger.info(
                "[ShortTermChat] 分段撰写 chunk=%s chars=%d finish=%s",
                chunk,
                len(piece),
                resp.finish_reason,
            )
    return "\n\n".join(parts).strip()


def _run_market_only_text(
    *,
    messages: List[Dict[str, Any]],
    llm_adapter: LLMToolAdapter,
    cfg: Config,
    timeout: float,
    progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> RunLoopResult:
    """极致复盘无工具：单次文本生成（数据已预拉注入）。"""
    if progress_callback:
        progress_callback(
            {"type": "generating", "message": "基于预拉盘面数据撰写极致复盘八节…"}
        )
    resp = llm_adapter.call_text(
        messages,
        max_tokens=_short_term_max_output_tokens(cfg, market_text_only=True),
        timeout=timeout if timeout > 0 else None,
    )
    content = (resp.content or "").strip()
    ok = bool(content) and (resp.provider or "") != "error"
    return RunLoopResult(
        success=ok,
        content=content,
        tool_calls_log=[],
        total_steps=1,
        total_tokens=(resp.usage or {}).get("total_tokens", 0),
        provider=resp.provider,
        models_used=[resp.model or resp.provider] if resp.provider else [],
        finish_reason=resp.finish_reason or ("stop" if ok else "error"),
        messages=messages,
        error=None if ok else (content or "empty_response"),
    )


def _run_practice_lite_text(
    *,
    messages: List[Dict[str, Any]],
    llm_adapter: LLMToolAdapter,
    cfg: Config,
    timeout: float,
    progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> RunLoopResult:
    """次日推荐 lite：无工具，单次文本生成。"""
    if progress_callback:
        progress_callback(
            {"type": "generating", "message": "基于极致复盘归档生成次日推荐…"}
        )
    resp = llm_adapter.call_text(
        messages,
        max_tokens=_short_term_max_output_tokens(cfg, practice_lite=True),
        timeout=timeout if timeout > 0 else None,
    )
    content = (resp.content or "").strip()
    ok = bool(content) and (resp.provider or "") != "error"
    return RunLoopResult(
        success=ok,
        content=content,
        tool_calls_log=[],
        total_steps=1,
        total_tokens=(resp.usage or {}).get("total_tokens", 0),
        provider=resp.provider,
        models_used=[resp.model or resp.provider] if resp.provider else [],
        finish_reason=resp.finish_reason or ("stop" if ok else "error"),
        messages=messages,
        error=None if ok else (content or "empty_response"),
    )


def _validate_and_repair_market_output(
    *,
    content: str,
    message: str,
    messages: List[Dict[str, Any]],
    snapshot: Dict[str, Any],
    registry,
    llm_adapter: LLMToolAdapter,
    cfg: Config,
    max_steps: int,
    timeout: float,
    result,
    total_steps: int,
    progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    practice_lite: bool = False,
    practice_append_only: bool = False,
    practice_bar_date: str = "",
    practice_staged: bool = False,
) -> tuple[str, RunLoopResult, int, Optional[Dict[str, Any]]]:
    from src.services.short_term_assistant_validate import (
        _looks_truncated_market_output,
        build_validation_retry_prompt,
        pick_market_only_continuation_chunk,
        validate_assistant_market_output,
        validate_assistant_practice_output,
    )

    market_only = is_market_review_only_query(message) and not practice_lite
    practice_mode = bool(
        practice_append_only or practice_lite or practice_staged
    ) and not market_only
    retry_on = bool(getattr(cfg, "short_term_assistant_validate_retry", True))
    body = content
    loop_result = result
    steps = total_steps
    max_continuations = 4 if market_only else 1
    continuation_used = 0
    rewrite_count = 0
    max_rewrites = (
        int(getattr(cfg, "short_term_practice_validate_max_retries", 3) or 3)
        if practice_mode
        else 1
    )
    expected_market_bar_date = str(
        (snapshot or {}).get("effective_trading_date")
        or (snapshot or {}).get("market_bar_date")
        or ""
    ).strip()[:10]
    auto_align_used = False
    staged_used = False

    if market_only and retry_on and body:
        vr0 = validate_assistant_market_output(
            body,
            message=message,
            expected_bar_date=expected_market_bar_date,
        )
        need_staged = (
            vr0.errors
            and (
                len(body) < 1200
                or _looks_truncated_market_output(body)
                or getattr(loop_result, "truncated", False)
            )
        )
        if need_staged and not staged_used:
            staged_used = True
            staged_body = _write_market_only_staged(
                llm_adapter=llm_adapter,
                messages=messages,
                cfg=cfg,
                progress_callback=progress_callback,
            )
            if staged_body and len(staged_body) > len(body) * 0.8:
                body = staged_body
                loop_result = RunLoopResult(
                    success=True,
                    content=body,
                    tool_calls_log=list(loop_result.tool_calls_log),
                    total_steps=loop_result.total_steps,
                    total_tokens=loop_result.total_tokens,
                    provider=loop_result.provider,
                    models_used=list(loop_result.models_used),
                    finish_reason="stop",
                    messages=messages,
                )

    while True:
        if market_only:
            vr = validate_assistant_market_output(
                body,
                message=message,
                expected_bar_date=expected_market_bar_date,
            )
        else:
            vr = validate_assistant_practice_output(
                body,
                message=message,
                snapshot=snapshot,
                practice_lite=practice_lite,
                practice_append_only=practice_append_only,
            )
        if vr.ok or not retry_on:
            return body, loop_result, steps, vr.to_dict()

        if practice_mode and not auto_align_used:
            from src.services.short_term_assistant_practice import (
                practice_reco_text_for_validation,
            )
            from src.services.short_term_assistant_validate import (
                try_auto_align_practice_prices,
            )

            auto_align_used = True
            reco_src = practice_reco_text_for_validation(
                body, practice_append_only=practice_append_only
            )
            aligned_reco, did = try_auto_align_practice_prices(reco_src, snapshot)
            if did:
                if practice_append_only and reco_src != body:
                    from src.services.short_term_assistant_practice import (
                        extract_recommendation_only,
                    )

                    reco_only = extract_recommendation_only(body) or reco_src
                    if reco_only in body:
                        body = body.replace(reco_only, aligned_reco, 1)
                    else:
                        body = aligned_reco
                else:
                    body = aligned_reco
                loop_result = RunLoopResult(
                    success=True,
                    content=body,
                    tool_calls_log=list(loop_result.tool_calls_log),
                    total_steps=loop_result.total_steps,
                    total_tokens=loop_result.total_tokens,
                    provider=loop_result.provider,
                    models_used=list(loop_result.models_used),
                    finish_reason="stop",
                    messages=messages,
                )
                logger.info("[ShortTermChat] 次日推荐已自动对齐涨停池买点价")
                continue

        truncated = (
            getattr(loop_result, "truncated", False)
            or _looks_truncated_market_output(body)
            or any("截断" in e for e in vr.errors)
        )
        if truncated and continuation_used < max_continuations:
            continuation_used += 1
            chunk = pick_market_only_continuation_chunk(body, vr) if market_only else "all"
            body = _continue_truncated_market_output(
                llm_adapter=llm_adapter,
                messages=messages,
                partial_content=body,
                cfg=cfg,
                chunk=chunk,
                progress_callback=progress_callback,
            )
            loop_result = RunLoopResult(
                success=True,
                content=body,
                tool_calls_log=list(loop_result.tool_calls_log),
                total_steps=loop_result.total_steps,
                total_tokens=loop_result.total_tokens,
                provider=loop_result.provider,
                models_used=list(loop_result.models_used),
                finish_reason="stop",
                messages=messages,
            )
            continue

        if rewrite_count >= max_rewrites:
            return body, loop_result, steps, vr.to_dict()

        rewrite_count += 1
        fix_prompt = build_validation_retry_prompt(
            vr,
            market_only=market_only,
            practice_append_only=practice_append_only,
            snapshot=snapshot,
        )
        retry_messages = list(messages)
        retry_messages.append({"role": "assistant", "content": body})
        retry_messages.append({"role": "user", "content": fix_prompt})
        try:
            if practice_lite or (practice_staged and practice_append_only):
                from src.services.short_term_assistant_practice import (
                    extract_recommendation_only,
                    merge_practice_with_market_archive,
                    get_assistant_market_body_for_practice,
                )

                retry_resp = llm_adapter.call_text(
                    retry_messages,
                    max_tokens=_short_term_max_output_tokens(
                        cfg, practice_lite=practice_lite or practice_staged
                    ),
                    timeout=min(180.0, timeout) if timeout > 0 else 180.0,
                )
                retry_content = (retry_resp.content or "").strip()
                if practice_staged and practice_append_only and practice_bar_date:
                    reco_only = extract_recommendation_only(retry_content) or retry_content
                    archive_body = get_assistant_market_body_for_practice(
                        practice_bar_date, max_chars=0
                    ) or ""
                    retry_content = merge_practice_with_market_archive(
                        archive_body, reco_only
                    )
                retry_result = RunLoopResult(
                    success=bool(retry_content),
                    content=retry_content,
                    tool_calls_log=list(loop_result.tool_calls_log),
                    total_steps=int(loop_result.total_steps or 1) + 1,
                    total_tokens=int(loop_result.total_tokens or 0)
                    + (retry_resp.usage or {}).get("total_tokens", 0),
                    provider=retry_resp.provider,
                    models_used=list(loop_result.models_used)
                    + ([retry_resp.model or retry_resp.provider]
                       if retry_resp.provider else []),
                    finish_reason=retry_resp.finish_reason or "stop",
                    messages=retry_messages,
                )
            else:
                retry_result = run_agent_loop(
                    messages=retry_messages,
                    tool_registry=registry,
                    llm_adapter=llm_adapter,
                    max_steps=max_steps,
                    max_wall_clock_seconds=timeout if timeout > 0 else None,
                    max_output_tokens=_short_term_max_output_tokens(
                        cfg, practice_lite=practice_lite
                    ),
                    progress_callback=progress_callback,
                )
            steps += int(retry_result.total_steps or 0)
            retry_content = (retry_result.content or "").strip()
            if retry_content:
                body = retry_content
                loop_result = retry_result
        except Exception as exc:
            logger.warning("[ShortTermChat] 产出质检重试失败: %s", exc)
            return body, loop_result, steps, vr.to_dict()


def run_short_term_chat(
    message: str,
    *,
    session_id: Optional[str] = None,
    config: Optional[Config] = None,
    progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> ShortTermChatResult:
    """执行一轮短线助手对话（持久化到 conversation_messages）。"""
    cfg = config or get_config()
    sid = normalize_session_id(session_id)
    text = (message or "").strip()
    if not text:
        return ShortTermChatResult(
            success=False,
            content="",
            session_id=sid,
            error="消息不能为空",
        )

    practice_query = is_practice_recommendation_query(text)
    deep_market = is_market_analysis_query(text) and not practice_query
    market_only = is_market_review_only_query(text)
    diag: Optional[AnalysisRunDiagnostics] = None

    try:
        llm_adapter = LLMToolAdapter(cfg)
        llm_adapter._config.llm_temperature = float(
            getattr(cfg, "short_term_llm_temperature", 0.4)
        )
    except Exception as exc:
        logger.warning("[ShortTermChat] LLM 初始化失败: %s", exc)
        return ShortTermChatResult(
            success=False,
            content="",
            session_id=sid,
            error=str(exc),
        )

    from src.agent.conversation import conversation_manager

    practice_lite = False
    practice_append_only = False
    practice_staged = False
    market_archive = None
    practice_bar_date = ""
    market_text_only = False

    # 极致复盘：先自动预拉当日大盘 JSON，再拉快照（避免回退旧日并覆盖旧归档）
    if deep_market:
        from src.core.trading_calendar import get_effective_trading_date

        effective_bd = get_effective_trading_date("cn").strftime("%Y-%m-%d")
        try:
            _, prefetch_src = ensure_short_term_market_cache(
                effective_bd, force_refresh=True, config=cfg
            )
            logger.info(
                "[ShortTermChat] 极致复盘已预拉大盘缓存 bar=%s source=%s",
                effective_bd,
                prefetch_src,
            )
        except Exception as exc:
            logger.warning(
                "[ShortTermChat] 极致复盘大盘自动预拉失败（将尽量用已有缓存）: %s",
                exc,
            )
        snapshot = build_short_term_chat_memory_snapshot(
            cache_only=False, force_refresh=True
        )
        if market_only and bool(
            getattr(cfg, "short_term_market_text_only_enabled", True)
        ):
            facts = snapshot.get("market_facts") if isinstance(snapshot, dict) else None
            market_text_only = _is_market_facts_ready(facts)
            if market_text_only:
                logger.info(
                    "[ShortTermChat] 极致复盘启用无工具模式 bar=%s",
                    (facts or {}).get("bar_date"),
                )
    elif practice_query and not market_only:
        from src.core.trading_calendar import get_effective_trading_date

        practice_bar_date = get_effective_trading_date("cn").strftime("%Y-%m-%d")
        try:
            _, prefetch_src = ensure_short_term_market_cache(
                practice_bar_date, force_refresh=False, config=cfg
            )
            logger.info(
                "[ShortTermChat] 次日推荐预拉 T 日大盘缓存 bar=%s source=%s",
                practice_bar_date,
                prefetch_src,
            )
        except Exception as exc:
            logger.warning(
                "[ShortTermChat] 次日推荐大盘缓存预拉失败（将尽量用已有）: %s",
                exc,
            )
        snapshot = build_short_term_chat_memory_snapshot(
            cache_only=False,
            force_refresh=True,
            include_post_bar_news=True,
        )
    else:
        snapshot = build_short_term_chat_memory_snapshot(cache_only=True)

    if practice_query and not market_only:
        from src.services.short_term_assistant_practice import (
            is_assistant_market_archive_ready,
            load_assistant_market_archive,
        )

        practice_bar_date = str(
            snapshot.get("effective_trading_date")
            or snapshot.get("market_bar_date")
            or practice_bar_date
            or ""
        )
        if practice_bar_date and is_assistant_market_archive_ready(practice_bar_date):
            market_archive = load_assistant_market_archive(practice_bar_date)
            practice_append_only = bool(market_archive)
            if practice_append_only:
                practice_staged = bool(
                    getattr(cfg, "short_term_practice_staged_enabled", False)
                )
                logger.info(
                    "[ShortTermChat] 次日推荐复用归档 bar=%s path=%s staged=%s",
                    practice_bar_date,
                    (market_archive or {}).get("report_md"),
                    practice_staged,
                )
        elif practice_bar_date:
            logger.warning(
                "[ShortTermChat] 无 %s 极致复盘归档，次日推荐将走完整工具链（须先极致复盘更佳）",
                practice_bar_date,
            )

    if deep_market:
        run_type = (
            "short_term_chat_practice_staged"
            if practice_staged
            else "short_term_chat_market"
        )
        diag = AnalysisRunDiagnostics(
            run_type=run_type,
            session_id=sid,
        )
        diag.note("ths_news_store", ths_news_store_status())
        mf = snapshot.get("market_facts") if isinstance(snapshot, dict) else None
        if isinstance(mf, dict):
            diag.bar_date = str(mf.get("bar_date") or "")
            diag.record_market_facts_gaps(mf)

    history = conversation_manager.get_history(sid)
    is_first_turn = len(history) == 0

    messages: List[Dict[str, Any]] = [
        {
            "role": "system",
            "content": build_short_term_chat_system(
                ultimate=True,
                market_only=market_only,
                market_text_only=market_text_only,
                practice_lite=practice_lite,
                practice_append_only=practice_append_only,
            ),
        },
    ]
    messages.extend(history)
    user_content = _build_user_message(
        text,
        snapshot=snapshot,
        is_first_turn=is_first_turn,
        deep_market=deep_market,
        practice_lite=practice_lite,
        practice_append_only=practice_append_only,
        market_archive=market_archive,
        market_text_only=market_text_only,
    )
    if market_text_only and bool(
        getattr(cfg, "short_term_market_prefetch_external_review", True)
    ):
        ext_bd = str(
            (snapshot.get("market_facts") or {}).get("bar_date")
            or snapshot.get("market_bar_date")
            or snapshot.get("effective_trading_date")
            or ""
        ).strip()[:10]
        ext_timeout = float(
            getattr(cfg, "short_term_market_external_review_timeout_s", 45) or 45
        )
        ext_block = _build_market_external_review_block(
            ext_bd, timeout_s=ext_timeout
        )
        if ext_block:
            user_content = f"{user_content}\n{ext_block}"
    messages.append({"role": "user", "content": user_content})

    registry = build_short_term_agent_registry()
    base_steps = max(3, int(getattr(cfg, "short_term_agent_max_steps", 6)))
    practice_text_only = bool(
        practice_append_only and market_archive and not practice_staged
    )
    if deep_market:
        max_steps = max(base_steps, 12)
    elif practice_query and practice_append_only:
        max_steps = max(base_steps, 8)
    elif practice_query:
        max_steps = max(base_steps, 8)
    else:
        max_steps = base_steps
    timeout = float(getattr(cfg, "short_term_agent_timeout_s", 180) or 180)
    if practice_staged and practice_append_only and market_archive:
        staged_timeout = float(
            getattr(cfg, "short_term_practice_staged_timeout_s", 900) or 900
        )
        timeout = staged_timeout
    elif practice_query and practice_append_only and timeout < 300:
        # append 模式常携带较长上下文，给最终生成留足 wall-clock 预算。
        timeout = 300.0
    elif deep_market and timeout < 300:
        timeout = 360.0
    if market_text_only:
        text_timeout = float(
            getattr(cfg, "short_term_market_text_timeout_s", 480) or 480
        )
        timeout = max(timeout, text_timeout)

    try:
        if practice_staged and practice_append_only and market_archive:
            from src.services.short_term_practice_staged import (
                run_practice_staged_recommendations,
            )

            staged = run_practice_staged_recommendations(
                bar_date=practice_bar_date,
                snapshot=snapshot,
                market_archive=market_archive,
                llm_adapter=llm_adapter,
                cfg=cfg,
                progress_callback=progress_callback,
            )
            result = staged.to_run_loop_result()
        elif practice_text_only:
            logger.info(
                "[ShortTermChat] 次日推荐走无工具单次生成（已有归档，避免步数被 quote 占满）"
            )
            result = _run_practice_lite_text(
                messages=messages,
                llm_adapter=llm_adapter,
                cfg=cfg,
                timeout=timeout,
                progress_callback=progress_callback,
            )
        elif market_text_only:
            logger.info(
                "[ShortTermChat] 极致复盘走无工具单次生成（已预拉 market_facts，"
                "避免 step1 五工具并行超时）"
            )
            result = _run_market_only_text(
                messages=messages,
                llm_adapter=llm_adapter,
                cfg=cfg,
                timeout=timeout,
                progress_callback=progress_callback,
            )
        else:
            tool_batch_timeout = None
            if deep_market and market_only:
                tool_batch_timeout = float(
                    getattr(cfg, "short_term_market_tool_batch_timeout_s", 120) or 120
                )
            result = run_agent_loop(
                messages=messages,
                tool_registry=registry,
                llm_adapter=llm_adapter,
                max_steps=max_steps,
                max_wall_clock_seconds=timeout if timeout > 0 else None,
                max_output_tokens=_short_term_max_output_tokens(cfg),
                tool_call_timeout_seconds=tool_batch_timeout,
                progress_callback=progress_callback,
            )
    except Exception as exc:
        logger.warning("[ShortTermChat] 对话失败: %s", exc)
        return ShortTermChatResult(
            success=False,
            content="",
            session_id=sid,
            error=str(exc),
        )

    model_content = (result.content or "").strip()
    content = model_content
    total_steps = int(result.total_steps or 0)
    validation_dict: Optional[Dict[str, Any]] = None

    if content and result.success and (deep_market or practice_query):
        from src.services.short_term_assistant_validate import strip_assistant_qc_footer

        content, result, total_steps, validation_dict = _validate_and_repair_market_output(
            content=content,
            message=text,
            messages=messages,
            snapshot=snapshot,
            registry=registry,
            llm_adapter=llm_adapter,
            cfg=cfg,
            max_steps=max_steps,
            timeout=timeout,
            result=result,
            total_steps=total_steps,
            progress_callback=progress_callback,
            practice_lite=practice_lite,
            practice_append_only=practice_append_only,
            practice_bar_date=practice_bar_date,
            practice_staged=practice_staged,
        )
        model_content = strip_assistant_qc_footer(model_content)
        content = strip_assistant_qc_footer(content)

        if (
            practice_staged
            and practice_append_only
            and validation_dict
            and not validation_dict.get("ok")
        ):
            result = RunLoopResult(
                success=False,
                content="",
                tool_calls_log=list(result.tool_calls_log),
                total_steps=total_steps,
                total_tokens=result.total_tokens,
                provider=result.provider,
                models_used=list(result.models_used),
                finish_reason="error",
                messages=messages,
                error="产出质检未通过",
            )
            content = ""
        elif practice_append_only:
            pass
        elif (validation_dict or {}).get("errors"):
            vr_errors = (validation_dict or {}).get("errors") or []
            footer_lines = ["", "---", "", "⚠️ **产出质检（请人工复核后再实盘）**", ""]
            footer_lines.extend(f"- {e}" for e in vr_errors[:10])
            warnings = (validation_dict or {}).get("warnings") or []
            if warnings:
                footer_lines.append("")
                footer_lines.append("*提示*：" + "；".join(warnings[:4]))
            content = content.rstrip() + "\n".join(footer_lines)

    if (
        practice_append_only
        and practice_bar_date
        and content
        and not practice_staged
        and (validation_dict is None or validation_dict.get("ok"))
    ):
        content = _merge_practice_with_archive_if_needed(
            content,
            practice_append_only=True,
            bar_date=practice_bar_date,
        )

    if practice_append_only and practice_bar_date and model_content and result.success:
        display_content = _practice_chat_display_content(
            model_content,
            practice_bar_date=practice_bar_date,
            validation_dict=validation_dict,
        )
    else:
        display_content = content

    if diag is not None:
        diag.absorb_agent_loop(result, timeout_s=timeout if timeout > 0 else None)
        for e in (validation_dict or {}).get("errors") or []:
            diag.issue("validation_failed", str(e), severity="error")
        if isinstance(snapshot, dict):
            snapshot = {**snapshot, "run_diagnostics": diag.to_dict()}

    conversation_manager.add_message(sid, "user", text)
    if content and result.success:
        conversation_manager.add_message(sid, "assistant", display_content)
        archived: Optional[str] = None
        archived_market: Optional[str] = None
        try:
            from src.services.short_term_assistant_practice import (
                save_assistant_market_analysis,
                save_assistant_practice,
            )

            repo = Path(__file__).resolve().parents[2]
            mpath = None
            if not practice_append_only:
                from src.services.short_term_assistant_practice import (
                    resolve_assistant_market_archive_bar_date,
                )

                mpath = save_assistant_market_analysis(
                    message=text,
                    content=content,
                    session_id=sid,
                    bar_date=resolve_assistant_market_archive_bar_date(snapshot),
                    snapshot=snapshot,
                    validation=validation_dict,
                )
            if mpath:
                archived_market = str(mpath.relative_to(repo))

            path = None
            if is_practice_recommendation_query(text) or "次日实战推荐" in content:
                path = save_assistant_practice(
                    message=text,
                    content=content,
                    session_id=sid,
                    snapshot=snapshot,
                    validation=validation_dict,
                )
            if path:
                archived = str(path.relative_to(repo))
            if diag is not None:
                diag.save()
        except Exception as exc:
            logger.warning("[ShortTermChat] 实战归档失败: %s", exc)
            if diag is not None:
                diag.issue("archive_failed", str(exc)[:200], severity="warning")
                diag.save()
        return ShortTermChatResult(
            success=True,
            content=display_content,
            session_id=sid,
            error=result.error,
            total_steps=total_steps,
            archived_report=archived,
            archived_market_report=archived_market,
            validation=validation_dict,
        )

    friendly = _format_chat_failure(
        result,
        practice_lite=practice_lite,
        practice_append_only=practice_append_only,
        practice_staged=practice_staged,
        market_only=market_only,
    )
    if diag is not None:
        diag.absorb_agent_loop(result, timeout_s=timeout if timeout > 0 else None)
        diag.save()
    conversation_manager.add_message(sid, "assistant", friendly)
    return ShortTermChatResult(
        success=False,
        content=friendly,
        session_id=sid,
        error=result.error or "empty_response",
        total_steps=result.total_steps,
    )
