# -*- coding: utf-8 -*-
"""短线 Web Agent：从本地 data/reports 组装可对话记忆快照。"""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from src.core.trading_calendar import get_effective_trading_date
from src.modules.knowledge_manager import KnowledgeManager
from src.modules.strategy_adjuster import (
    build_active_strategy_summary,
    list_adjustment_history,
)

_REPO_ROOT = Path(__file__).resolve().parents[2]
_REPORTS = _REPO_ROOT / "reports"
_DATA = _REPO_ROOT / "data"


def _read_text(path: Path, limit: int = 12000) -> str:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return ""
    if len(text) <= limit:
        return text
    return text[:limit] + "\n…(已截断)"


def _latest_glob(pattern: str) -> Optional[Path]:
    paths = sorted(_REPORTS.glob(pattern))
    return paths[-1] if paths else None


def _extract_llm_section(md: str) -> str:
    if "## LLM" not in md:
        return ""
    start = md.find("## LLM")
    end = md.find("\n---\n", start)
    chunk = md[start:end] if end > start else md[start:]
    return chunk.strip()[:8000]


def _load_winrate_tail(n: int = 8) -> List[Dict[str, str]]:
    path = _REPORTS / "winrate_compare.md"
    if not path.is_file():
        return []
    rows: List[Dict[str, str]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.startswith("| 2026-"):
            continue
        parts = [p.strip() for p in line.split("|") if p.strip()]
        if len(parts) >= 7:
            rows.append(
                {
                    "eval_date": parts[0],
                    "dp_close": parts[1],
                    "st_close": parts[4],
                }
            )
    return rows[-n:]


def _emotion_from_market_facts(facts: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not facts or not isinstance(facts.get("emotion"), dict):
        return None
    em = facts["emotion"]
    stats = facts.get("market_stats") if isinstance(facts.get("market_stats"), dict) else {}
    return {
        "bar_date": facts.get("bar_date") or facts.get("requested_bar_date"),
        "phase": em.get("phase"),
        "sub_phase": em.get("sub_phase"),
        "participation_mode": em.get("participation_mode"),
        "limit_up": stats.get("limit_up_count"),
        "limit_down": stats.get("limit_down_count"),
        "up_ratio": stats.get("up_ratio"),
        "tomorrow_hint": em.get("tomorrow_hint"),
        "source": "market_facts_live" if facts.get("force_refresh") else "market_facts",
    }


def _load_market_emotion(bar_date: str) -> Optional[Dict[str, Any]]:
    path = _DATA / "short_term_market" / f"{bar_date}.json"
    if not path.is_file():
        return None
    try:
        snap = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None
    em = snap.get("emotion") or {}
    if em:
        stats = em.get("stats") or {}
        return {
            "bar_date": bar_date,
            "phase": em.get("phase"),
            "participation_mode": em.get("participation_mode"),
            "limit_up": stats.get("limit_up_count"),
            "limit_down": stats.get("limit_down_count"),
            "up_ratio": None,
            "tomorrow_hint": em.get("tomorrow_hint"),
            "source": "short_term_market_cache",
        }
    try:
        from src.services.short_term_emotion import build_emotion_from_snapshot

        stats = snap.get("market_stats") or {}
        limit_rows = list(snap.get("limit_up_pool") or [])
        built = build_emotion_from_snapshot(market_stats=stats, limit_rows=limit_rows)
        return {
            "bar_date": bar_date,
            "phase": built.phase,
            "participation_mode": built.participation_mode,
            "limit_up": stats.get("limit_up_count"),
            "limit_down": stats.get("limit_down_count"),
            "up_ratio": None,
            "tomorrow_hint": built.tomorrow_hint,
            "source": "short_term_market_cache",
        }
    except Exception:
        return None


def ensure_short_term_market_cache(
    bar_date: str,
    *,
    force_refresh: bool = False,
    config: Any = None,
) -> Tuple[Dict[str, Any], str]:
    """Web 极致复盘：确保 ``data/short_term_market/{date}.json`` 全量包存在。

    缺文件或 ``force_refresh`` 时走 ``fetch_full_market_bundle``（与 CLI
    ``--short-term-fetch-market`` 同源），避免静默回退到更早交易日。
    """
    from data_provider.base import DataFetcherManager
    from src.services.short_term_market_cache import get_or_fetch_market_snapshot

    bd = (bar_date or "").strip()[:10]
    if not bd:
        bd = get_effective_trading_date("cn").strftime("%Y-%m-%d")
    snap, source = get_or_fetch_market_snapshot(
        DataFetcherManager(),
        bd,
        use_live_market_stats=True,
        force_refresh=force_refresh,
        prefer_full_bundle=True,
        config=config,
    )
    return snap, source


def build_short_term_chat_memory_snapshot(
    *,
    cache_only: bool = True,
    force_refresh: bool = False,
    include_post_bar_news: bool = False,
) -> Dict[str, Any]:
    """构建注入对话的本地记忆（控制体积，避免撑爆上下文）。

    ``force_refresh=True``（Web 打开/点刷新）：拉 live 指数/资金流并刷新
    ``market_facts`` / ``active_strategy`` 时间戳；仍优先当前有效交易日基准。
    """
    effective = get_effective_trading_date("cn").strftime("%Y-%m-%d")
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    live = force_refresh or not cache_only

    review_path = _latest_glob("short_term_review_*.md")
    review_meta: Dict[str, Any] = {}
    if review_path:
        md = _read_text(review_path, limit=4000)
        m_bar = re.search(r"技术面基准日[：:]\s*(\d{4}-\d{2}-\d{2})", md)
        m_gen = re.search(r"生成[：:]\s*(\d{4}-\d{2}-\d{2})", md)
        review_meta = {
            "report_file": review_path.name,
            "bar_date": m_bar.group(1) if m_bar else None,
            "generated": m_gen.group(1) if m_gen else None,
            "reference_only": True,
            "note": "历史 CLI 归档，小助手禁止抄其中推荐票",
        }

    bar_for_market = effective
    winrate_rows = _load_winrate_tail()
    track_pool_n = 0
    tp = _DATA / "track_pool.json"
    if tp.is_file():
        try:
            pool = json.loads(tp.read_text(encoding="utf-8"))
            if isinstance(pool, list):
                track_pool_n = len(pool)
        except json.JSONDecodeError:
            pass

    summary_parts = [
        f"有效交易日: {effective}",
        f"行情基准日: {bar_for_market}",
        f"跟踪池 {track_pool_n} 只",
    ]
    if winrate_rows:
        last = winrate_rows[-1]
        summary_parts.append(
            f"胜率表末行 eval={last['eval_date']} DP={last['dp_close']} ST={last['st_close']}"
        )

    km = KnowledgeManager()
    knowledge_summary = km.build_summary(max_chars=800)
    master_playbook_summary = km.build_playbook_summary(max_chars=500)
    recent_lessons = km.list_lessons(limit=6)
    active_strategy = km.get_active_strategy()
    if isinstance(active_strategy, dict):
        active_strategy = {**active_strategy, "as_of": now_str, "bar_date": effective}
    strategy_summary = build_active_strategy_summary(
        active_strategy=active_strategy, max_chars=600
    )
    adjustment_history_tail = list_adjustment_history(limit=3)
    if active_strategy:
        summary_parts.append(strategy_summary.split("\n")[0][:120])

    ths_flash: List[Dict[str, Any]] = []
    try:
        from src.services.ths_realtime_news_store import get_recent_headlines

        ths_flash = get_recent_headlines(limit=8, max_age_hours=12)
    except Exception:
        ths_flash = []

    market_facts: Optional[Dict[str, Any]] = None
    try:
        from src.services.short_term_market_facts import build_market_facts_for_chat

        market_facts = build_market_facts_for_chat(
            bar_for_market,
            cache_only=not live,
            force_refresh=force_refresh,
        )
    except Exception:
        market_facts = None

    market_emotion = _emotion_from_market_facts(market_facts) or _load_market_emotion(
        str((market_facts or {}).get("bar_date") or bar_for_market)
    )
    if market_emotion and market_facts and market_facts.get("cache_stale"):
        market_emotion = {
            **market_emotion,
            "cache_stale": True,
            "requested_bar_date": market_facts.get("requested_bar_date"),
        }

    actual_bar = (market_facts or {}).get("bar_date") or bar_for_market
    if market_facts and market_facts.get("cache_stale"):
        summary_parts.append(
            f"⚠️ 本地大盘缓存为 {actual_bar}（请求 {effective}），live 指数/资金流已刷新"
        )

    post_bar_news: Optional[Dict[str, Any]] = None
    if include_post_bar_news and actual_bar:
        try:
            from src.services.short_term_assistant_practice import build_post_bar_news_overlay

            post_bar_news = build_post_bar_news_overlay(
                str(actual_bar),
                limit=25,
                refresh=True,
                snapshot={"market_facts": market_facts} if market_facts else None,
            )
        except Exception:
            post_bar_news = None

    snap: Dict[str, Any] = {
        "as_of": now_str,
        "snapshot_refreshed_at": now_str,
        "force_refresh": force_refresh,
        "effective_trading_date": effective,
        "market_bar_date": actual_bar,
        "requested_market_bar_date": effective,
        "market_cache_stale": bool((market_facts or {}).get("cache_stale")),
        "assistant_mode": "independent_practice",
        "summary_line": "；".join(summary_parts),
        "latest_review": review_meta,
        "market_emotion": market_emotion,
        "market_facts": market_facts,
        "winrate_recent": winrate_rows,
        "strategy_knowledge_summary": knowledge_summary,
        "master_selection_playbook_summary": master_playbook_summary,
        "strategy_knowledge_recent": recent_lessons,
        "active_strategy": active_strategy,
        "active_strategy_summary": strategy_summary,
        "active_strategy_explain": (
            (active_strategy or {}).get("summary_compact")
            or (active_strategy or {}).get("explain")
            or strategy_summary
        ),
        "adjustment_history_recent": adjustment_history_tail,
        "ths_realtime_headlines": ths_flash,
        "data_roots": {
            "reports": str(_REPORTS),
            "short_term_market": str(_DATA / "short_term_market"),
            "short_term_scores": str(_DATA / "short_term_scores"),
            "winrate_history": str(_DATA / "winrate_compare_history.json"),
            "strategy_knowledge": str(km.path),
            "ths_realtime_news": str(_DATA / "ths_realtime_news.json"),
        },
    }
    if post_bar_news is not None:
        snap["post_bar_news_overlay"] = post_bar_news
    return snap


def build_welcome_snapshot_markdown(snapshot: Optional[Dict[str, Any]] = None) -> str:
    """Web 助手首条回复前置：策略快照 Markdown（与前端展示一致）。"""
    snap = snapshot or build_short_term_chat_memory_snapshot()
    em = snap.get("market_emotion") or {}
    active = snap.get("active_strategy") or {}
    params = active.get("params") or {}
    expl = active.get("explanation") or {}

    phase = (
        em.get("phase")
        or expl.get("emotion_phase")
        or active.get("phase_label")
        or "—"
    )
    max_total = params.get("max_total_position_pct")
    max_single = params.get("max_single_position_pct")
    if max_total is None and isinstance(active.get("params_after"), dict):
        max_total = active["params_after"].get("max_total_position_pct")
        max_single = active["params_after"].get("max_single_position_pct")
    max_reco = params.get("max_recommendations", "—")
    max_relay = params.get("max_relay_in_pool", "—")
    low_ratio = params.get("prefer_low_absorb_ratio")
    low_s = f"{float(low_ratio):.0%}" if low_ratio is not None else "—"

    adjustments = expl.get("adjustment_items") or active.get("adjustments") or []
    adj_line = "暂无额外动态规则，使用阶段默认参数。"
    if adjustments:
        last = adjustments[-1]
        rid = last.get("rule_id") or "—"
        reason = str(last.get("reason") or "")[:100]
        ld = last.get("lesson_date") or ""
        adj_line = f"[{rid}] {reason}" + (f"（信号日 {ld}）" if ld else "")

    risk_lines: List[str] = []
    hint = em.get("tomorrow_hint") or ""
    if hint:
        risk_lines.append(hint)
    mode = em.get("participation_mode") or active.get("participation_mode") or ""
    if mode == "empty_or_minimal":
        risk_lines.append("退潮/冰点：以低吸为主，可少量分歧接力/趋势/潜伏；总仓≤5~8%，单票≤3%。")
    elif mode == "light_only":
        risk_lines.append("高潮期：禁中后排接力追高，炸板率高时优先低吸。")
    risk_lines.append("纪律：止损 -1.5%，止盈 +8%~+10%。")
    if not risk_lines:
        risk_lines.append("严格执行仓位上限与止损纪律。")

    as_of = snap.get("as_of") or active.get("as_of") or "—"
    bar = snap.get("market_bar_date") or snap.get("effective_trading_date") or "—"
    stale_note = ""
    if snap.get("market_cache_stale"):
        stale_note = f"（本地涨跌统计截至 **{bar}**，指数/资金流为刷新后 live 数据）"

    return "\n".join(
        [
            "### 📊 当前策略快照",
            "",
            f"- **情绪阶段**：{phase}"
            + (f"（模式 `{mode}`）" if mode else ""),
            f"- **今日仓位建议**：总仓 ≤ **{max_total or '—'}%**，单票 ≤ **{max_single or '—'}%**",
            f"- **接力票上限**：**{max_relay}** 只 | **低吸占比目标**：**{low_s}**",
            f"- **最新策略调整依据**：{adj_line}",
            f"- **核心风险提示**",
            "",
            "> " + "\n> ".join(risk_lines),
            "",
            f"*数据截至 **{as_of}**；行情基准日 **{bar}**{stale_note}*",
            "*小助手独立实战，不绑 CLI demo 票池*",
        ]
    )
