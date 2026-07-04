# -*- coding: utf-8 -*-
"""
短线 Agent 日复盘：情绪周期 + 连板梯队 + 共振评分 + 操作归因。

与 stock_memory 互补：偏情绪/打板/超短，不替代深度个股档案。
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from data_provider.base import DataFetcherManager, normalize_stock_code
from src.config import Config, get_config
from src.core.trading_calendar import get_effective_trading_date
from src.services.short_term_agent import (
    build_risk_environment,
    run_short_term_review_llm,
)
from src.services.short_term_risk import apply_risk_score_adjustment
from src.services.short_term_emotion import build_emotion_from_snapshot
from src.services.short_term_market_cache import (
    get_or_fetch_market_snapshot,
    sector_dict_to_tuple,
)
from src.services.short_term_scores_cache import (
    candidates_fingerprint,
    load_scores_cache,
    save_scores_cache,
)
from src.services.short_term_scoring import score_universe
from src.services.short_term_scoring import resolve_short_term_weights
from src.services.stock_memory import (
    ACTIVE_TRACK_STATUSES,
    load_latest_review_log,
    load_track_pool,
)

logger = logging.getLogger(__name__)
_CN_TZ = timezone(timedelta(hours=8))
_CANDIDATE_TYPE_ORDER = (
    ("趋势票", "trend"),
    ("接力票", "relay"),
    ("低吸票", "dip_buy"),
    ("补涨票", "catch_up"),
)


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _short_term_data_dir() -> Path:
    d = _repo_root() / "data" / "short_term_review"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _build_candidates(
    pool: List[Dict[str, Any]],
    limit_rows: List[Dict[str, Any]],
    hot_rows: Optional[List[Dict[str, Any]]] = None,
    *,
    max_limit_extra: int = 15,
    max_hot_extra: int = 20,
) -> List[Dict[str, str]]:
    """跟踪池 + 同花顺热榜 + 涨停池补充（去重）。"""
    out: List[Dict[str, str]] = []
    seen: Set[str] = set()
    for item in pool:
        code = normalize_stock_code(str(item.get("code") or ""))
        if not code or code in seen:
            continue
        seen.add(code)
        out.append(
            {
                "code": code,
                "name": str(item.get("name") or code),
                "source": "track_pool",
            }
        )
    added_hot = 0
    for row in hot_rows or []:
        if added_hot >= max_hot_extra:
            break
        code = normalize_stock_code(str(row.get("code") or ""))
        if not code or code in seen:
            continue
        seen.add(code)
        out.append(
            {
                "code": code,
                "name": str(row.get("name") or code),
                "source": "hot_rank_pool",
            }
        )
        added_hot += 1
    added = 0
    for row in limit_rows:
        if added >= max_limit_extra:
            break
        code = normalize_stock_code(str(row.get("code") or ""))
        if not code or code in seen:
            continue
        seen.add(code)
        out.append(
            {
                "code": code,
                "name": str(row.get("name") or code),
                "source": "limit_up_pool",
            }
        )
        added += 1
    return out


def _format_sector_block(rankings: Any) -> List[str]:
    lines: List[str] = []
    if not rankings or not isinstance(rankings, tuple):
        return ["- 板块数据暂不可用"]
    top, bottom = rankings[0] or [], rankings[1] or []
    lines.append("**涨幅前列**")
    for s in top[:8]:
        if not isinstance(s, dict):
            continue
        name = s.get("name") or s.get("sector") or "?"
        chg = s.get("change_pct")
        lines.append(f"- {name}" + (f" {chg:+.2f}%" if chg is not None else ""))
    if bottom:
        lines.append("")
        lines.append("**跌幅前列**")
        for s in bottom[:5]:
            if not isinstance(s, dict):
                continue
            name = s.get("name") or s.get("sector") or "?"
            chg = s.get("change_pct")
            lines.append(f"- {name}" + (f" {chg:+.2f}%" if chg is not None else ""))
    return lines


def _format_ladder(limit_summary: Dict[str, Any]) -> List[str]:
    lines = [
        f"- 涨停池数量：**{limit_summary.get('count', 0)}**",
        f"- 最高连板：**{limit_summary.get('max_boards', 0)}** 板",
        f"- 平均连板：{limit_summary.get('avg_boards', 0)}",
    ]
    br = limit_summary.get("broken_rate")
    if br is not None:
        lines.append(f"- 炸板率（池内）：**{float(br) * 100:.1f}%**")
    tops = limit_summary.get("top_industries") or []
    if tops:
        ind_txt = "、".join(f"{x.get('name')}({x.get('count')})" for x in tops[:5])
        lines.append(f"- 行业集中：{ind_txt}")
    lines.append("")
    lines.append("**连板高标**")
    for ld in limit_summary.get("leaders") or []:
        lines.append(
            f"- {ld.get('code')} {ld.get('name')} "
            f"{ld.get('boards')}板 · {ld.get('industry') or '—'}"
            + (f" · 炸板{ld.get('break_count')}次" if ld.get("break_count") else "")
        )
    return lines


def _format_hot_stocks_block(hot_rows: List[Dict[str, Any]], max_n: int = 20) -> List[str]:
    if not hot_rows:
        return ["- 同花顺热度数据暂不可用"]
    lines: List[str] = []
    for idx, row in enumerate(hot_rows[:max_n], 1):
        rank = row.get("rank") or idx
        code = row.get("code") or "?"
        name = row.get("name") or code
        change_pct = row.get("change_pct")
        hot = row.get("hot")
        concept = row.get("concept")
        reason = row.get("rank_reason")
        extra: List[str] = []
        if change_pct is not None:
            try:
                extra.append(f"{float(change_pct):+.2f}%")
            except Exception:
                extra.append(str(change_pct))
        if hot is not None:
            try:
                extra.append(f"热度 {float(hot):.0f}")
            except Exception:
                extra.append(f"热度 {hot}")
        if concept:
            extra.append(str(concept))
        if reason:
            extra.append(str(reason))
        suffix = f" · {' · '.join(extra)}" if extra else ""
        lines.append(f"- {rank}. {code} {name}{suffix}")
    return lines


def _format_score_table(
    scores: List[Any],
    top_n: int,
    *,
    light_test: int = 52,
    strong_attack: int = 72,
) -> List[str]:
    lines = [
        "| 代码 | 名称 | 总分 | 档位 | 资金 | 情绪 | 筹码 | 技术 | 催化 | 来源 |",
        "| --- | --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for s in scores[:top_n]:
        b = s.breakdown
        lines.append(
            f"| {s.code} | {s.name} | **{s.total:.0f}** | {s.tier} | "
            f"{b.get('capital_flow', 0):.0f} | {b.get('emotion_position', 0):.0f} | "
            f"{b.get('chip', 0):.0f} | {b.get('technical', 0):.0f} | "
            f"{b.get('catalyst', 0):.0f} | {s.source} |"
        )
    alerts = [s for s in scores if s.total >= light_test]
    lines.append("")
    lines.append(
        f"> ≥{light_test} 分轻仓试错 **{len(alerts)}** 只；≥{strong_attack} 分强攻 "
        f"**{sum(1 for s in scores if s.total >= strong_attack)}** 只；"
        f"≥90 分 **{sum(1 for s in scores if s.total >= 90)}** 只"
    )
    return lines


def _review_log_summary_for_llm(scores: List[Any]) -> Optional[Dict[str, Any]]:
    """供 LLM 第四节「昨日验证」使用的精简 review_log。"""
    log = load_latest_review_log()
    if not log:
        return None
    items = log.get("items") or []
    by_code = {
        normalize_stock_code(str(it.get("code") or "")): it
        for it in items
        if isinstance(it, dict)
    }
    rows: List[Dict[str, str]] = []
    for s in scores[:15]:
        it = by_code.get(s.code)
        if not it:
            continue
        facts = it.get("facts") or {}
        ev = facts.get("evaluation") or {}
        rows.append(
            {
                "code": s.code,
                "name": s.name,
                "verdict": str(ev.get("verdict_label") or ev.get("verdict") or "—"),
                "excerpt": (it.get("report_excerpt") or "")[:200],
            }
        )
    if not rows:
        return None
    return {
        "log_date": log.get("date") or log.get("bar_date"),
        "items": rows,
        "hint": "对照昨日预测对错，反思今日仓位与打法是否过激进。",
    }


def _layer4_from_review_log(scores: List[Any]) -> List[str]:
    log = load_latest_review_log()
    if not log:
        return ["- 暂无 `review_log`，请先运行 `--stock-memory` 生成昨日预测对照。"]
    items = log.get("items") or []
    by_code = {
        normalize_stock_code(str(it.get("code") or "")): it for it in items if isinstance(it, dict)
    }
    lines = ["| 代码 | 名称 | 机器判定 | 摘要 |", "| --- | --- | --- | --- |"]
    for s in scores[:12]:
        it = by_code.get(s.code)
        if not it:
            continue
        facts = it.get("facts") or {}
        ev = facts.get("evaluation") or {}
        verdict = ev.get("verdict_label") or ev.get("verdict") or "—"
        excerpt = (it.get("report_excerpt") or "")[:120].replace("\n", " ")
        lines.append(f"| {s.code} | {s.name} | {verdict} | {excerpt or '—'} |")
    if len(lines) <= 2:
        return ["- review_log 中无跟踪池重合项。"]
    return lines


def _safe_float(value: Any) -> Optional[float]:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _safe_int(value: Any) -> int:
    try:
        return int(float(value or 0))
    except (TypeError, ValueError):
        return 0


def _normalize_trigger_prices(text: Optional[str]) -> Optional[str]:
    """
    将 LLM 表格里的“价格突破X后Y%（≈Z）”统一改写成程序计算结果，避免口径/算术漂移。
    """
    if not text:
        return text

    pattern = re.compile(
        r"价格突破(?P<base>\d+(?:\.\d+)?)后(?P<pct>\d+(?:\.\d+)?)%（≈(?P<approx>\d+(?:\.\d+)?)）"
    )

    def _repl(match: re.Match[str]) -> str:
        base = float(match.group("base"))
        pct = float(match.group("pct"))
        trigger = base * (1.0 + pct / 100.0)
        return (
            f"现价>={trigger:.2f} 才买"
            f"（基准{base:.2f}上破{pct:.1f}%）"
        )

    normalized = pattern.sub(_repl, text)

    vol_pattern = re.compile(r"[，,\s]*且?成交量[>=≥]+(?P<ratio>\d+(?:\.\d+)?)×平均")

    def _vol_repl(match: re.Match[str]) -> str:
        ratio = float(match.group("ratio"))
        # 对用户执行更友好：统一为量比阈值，并固定早盘主判断时段
        threshold = 1.5 if ratio >= 1.5 else 1.2
        return f"，且量比>={threshold:.1f}（09:40-10:30）"

    normalized = vol_pattern.sub(_vol_repl, normalized)
    # 明确屏蔽占位词，防止不可执行文案落地
    normalized = normalized.replace("（≈X）", "（触发价缺失，禁做）")
    normalized = normalized.replace("≈X", "触发价缺失")
    return normalized


def _infer_candidate_type(row: Dict[str, Any]) -> Dict[str, str]:
    breakdown = row.get("breakdown") or {}
    signals = [str(s) for s in (row.get("signals") or [])]
    market = row.get("market_snapshot") or {}
    hot = row.get("hot_snapshot") or {}
    quote = ((row.get("skill_data") or {}).get("quote") or {})
    source = str(row.get("source") or "")

    boards = _safe_int(market.get("consecutive_boards"))
    change_pct = _safe_float(market.get("change_pct"))
    if change_pct is None:
        change_pct = _safe_float(quote.get("change_pct"))
    volume_ratio = _safe_float(quote.get("volume_ratio"))
    capital = float(breakdown.get("capital_flow") or 0.0)
    technical = float(breakdown.get("technical") or 0.0)
    chip = float(breakdown.get("chip") or 0.0)
    hot_rank = _safe_int(hot.get("rank"))

    has_bullish_trend = any("多头" in s or "强烈" in s for s in signals)
    has_mainline = any("主线板块" in s for s in signals)
    has_chip_support = any("集中度" in s or "获利盘" in s for s in signals)
    market_confirmation = 0
    if hot_rank > 0:
        market_confirmation += 1
    if change_pct is not None and change_pct >= 3.0:
        market_confirmation += 1
    if volume_ratio is not None and volume_ratio >= 1.2:
        market_confirmation += 1
    if has_mainline:
        market_confirmation += 1

    if boards >= 2:
        return {
            "label": "接力票",
            "key": "relay",
            "reason": f"{boards}连板，高位接力属性更强",
        }
    if (
        technical >= 12
        and capital >= 16
        and boards == 0
        and (has_bullish_trend or (change_pct is not None and 4.0 <= change_pct < 9.8))
        and market_confirmation >= 2
    ):
        return {
            "label": "趋势票",
            "key": "trend",
            "reason": "技术、量价、热度中至少两项确认，属于客观趋势跟随",
        }
    if (
        chip >= 9
        and capital >= 18
        and boards == 0
        and (change_pct is None or change_pct < 5.0)
    ):
        return {
            "label": "低吸票",
            "key": "dip_buy",
            "reason": "筹码和资金承接尚可，更偏回踩低吸",
        }
    if (
        boards <= 1
        and (has_mainline or hot_rank > 0 or capital >= 22 or has_chip_support)
        and (change_pct is None or change_pct < 9.8)
    ):
        return {
            "label": "补涨票",
            "key": "catch_up",
            "reason": "主线或热度仍在，但更像补涨而非高位接力",
        }
    if (
        source == "track_pool"
        and boards == 0
        and market_confirmation < 2
        and technical >= 10
    ):
        return {
            "label": "补涨票",
            "key": "catch_up",
            "reason": "仅在跟踪池中出现且市场确认不足，不按趋势票处理",
        }
    if boards == 1:
        return {
            "label": "接力票",
            "key": "relay",
            "reason": "首板/弱连板，仍以接力博弈为主",
        }
    if chip >= 9:
        return {
            "label": "低吸票",
            "key": "dip_buy",
            "reason": "筹码结构相对占优，适合低吸视角",
        }
    return {
        "label": "趋势票" if technical >= 10 else "补涨票",
        "key": "trend" if technical >= 10 else "catch_up",
        "reason": "默认按技术趋势/补涨属性归类",
    }


def _merge_candidate_rows(*groups: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    seen: Set[str] = set()
    for group in groups:
        for row in group:
            code = normalize_stock_code(str(row.get("code") or ""))
            if not code or code in seen:
                continue
            seen.add(code)
            out.append(row)
    return out


def _candidate_objective_sort_key(row: Dict[str, Any]) -> tuple:
    breakdown = row.get("breakdown") or {}
    market = row.get("market_snapshot") or {}
    hot = row.get("hot_snapshot") or {}
    quote = ((row.get("skill_data") or {}).get("quote") or {})

    total = float(row.get("total") or 0.0)
    capital = float(breakdown.get("capital_flow") or 0.0)
    technical = float(breakdown.get("technical") or 0.0)
    chip = float(breakdown.get("chip") or 0.0)
    boards = _safe_int(market.get("consecutive_boards"))
    hot_rank = _safe_int(hot.get("rank"))
    change_pct = _safe_float(market.get("change_pct"))
    if change_pct is None:
        change_pct = _safe_float(quote.get("change_pct"))
    volume_ratio = _safe_float(quote.get("volume_ratio")) or 0.0
    market_confirmation = 0
    if hot_rank > 0:
        market_confirmation += 1
    if change_pct is not None and change_pct >= 3.0:
        market_confirmation += 1
    if volume_ratio >= 1.2:
        market_confirmation += 1
    if boards > 0:
        market_confirmation += 1
    hot_rank_score = 999 if hot_rank <= 0 else hot_rank
    return (
        -total,
        -market_confirmation,
        -capital,
        -technical,
        -chip,
        hot_rank_score,
    )


def _sort_candidate_rows_for_llm(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return sorted(rows, key=_candidate_objective_sort_key)


def _build_candidate_type_buckets(
    rows: List[Dict[str, Any]],
    *,
    per_bucket_limit: int = 4,
) -> Dict[str, Any]:
    buckets: Dict[str, List[Dict[str, Any]]] = {label: [] for label, _ in _CANDIDATE_TYPE_ORDER}
    for row in rows:
        label = str((row.get("candidate_type") or {}).get("label") or row.get("candidate_type_label") or "")
        if label not in buckets:
            continue
        if len(buckets[label]) >= per_bucket_limit:
            continue
        buckets[label].append(row)

    ordered_buckets = {
        label: items for label, _ in _CANDIDATE_TYPE_ORDER if (items := buckets.get(label))
    }
    summary = [
        {
            "type": label,
            "count": len(items),
            "codes": [str(it.get("code") or "") for it in items],
        }
        for label, items in ordered_buckets.items()
    ]
    return {"buckets": ordered_buckets, "summary": summary}


def _pick_diverse_candidate_rows(
    rows: List[Dict[str, Any]],
    *,
    max_n: int,
    min_distinct_types: int,
) -> List[Dict[str, Any]]:
    ordered_rows = _sort_candidate_rows_for_llm(rows)
    if not ordered_rows or max_n <= 0:
        return []

    picked: List[Dict[str, Any]] = []
    seen_codes: Set[str] = set()
    seen_types: Set[str] = set()

    if min_distinct_types > 1:
        by_type: Dict[str, List[Dict[str, Any]]] = {}
        for row in ordered_rows:
            label = str((row.get("candidate_type") or {}).get("label") or row.get("candidate_type_label") or "")
            if not label:
                continue
            by_type.setdefault(label, []).append(row)
        type_heads = _sort_candidate_rows_for_llm([items[0] for items in by_type.values() if items])
        for row in type_heads:
            code = normalize_stock_code(str(row.get("code") or ""))
            label = str((row.get("candidate_type") or {}).get("label") or row.get("candidate_type_label") or "")
            if not code or code in seen_codes or label in seen_types:
                continue
            picked.append(row)
            seen_codes.add(code)
            seen_types.add(label)
            if len(seen_types) >= min_distinct_types or len(picked) >= max_n:
                break

    for row in ordered_rows:
        if len(picked) >= max_n:
            break
        code = normalize_stock_code(str(row.get("code") or ""))
        if not code or code in seen_codes:
            continue
        picked.append(row)
        seen_codes.add(code)
    return picked


def _score_row_for_llm(
    score: Any,
    *,
    pool_meta: Optional[Dict[str, Any]] = None,
    limit_pool_index: Optional[Dict[str, Dict[str, Any]]] = None,
    hot_stock_index: Optional[Dict[str, Dict[str, Any]]] = None,
    skill_snapshot: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    row = score.to_dict()
    if pool_meta:
        row["pool_meta"] = pool_meta
    lp = (limit_pool_index or {}).get(score.code) or {}
    if lp:
        row["market_snapshot"] = {
            "change_pct": lp.get("change_pct"),
            "price": lp.get("price"),
            "amount": lp.get("amount"),
            "turnover_rate": lp.get("turnover_rate"),
            "consecutive_boards": lp.get("consecutive_boards"),
            "break_count": lp.get("break_count"),
            "industry": lp.get("industry"),
        }
    hot = (hot_stock_index or {}).get(score.code) or {}
    if hot:
        row["hot_snapshot"] = {
            "rank": hot.get("rank"),
            "hot": hot.get("hot"),
            "concept": hot.get("concept"),
            "rank_reason": hot.get("rank_reason"),
            "source": hot.get("source"),
        }
    if skill_snapshot:
        row["skill_data"] = skill_snapshot
    candidate_type = _infer_candidate_type(row)
    row["candidate_type"] = candidate_type
    row["candidate_type_label"] = candidate_type["label"]
    row["candidate_type_reason"] = candidate_type["reason"]
    return row


def build_markdown_report(
    *,
    today: str,
    bar_date: str,
    emotion: Any,
    sector_lines: List[str],
    hot_lines: List[str],
    ladder_lines: List[str],
    scores: List[Any],
    market_llm: Optional[str],
    stock_sections: List[str],
    top_n: int,
    weight_line: str,
    light_test: int = 52,
    strong_attack: int = 72,
    strategy_adjustment_md: Optional[str] = None,
) -> str:
    em = emotion.to_dict()
    stats = em.get("stats") or {}
    parts = [
        f"# 短线日复盘（{today}）",
        "",
        f"> 技术面基准日：{bar_date}  |  生成："
        f"{datetime.now(_CN_TZ).strftime('%Y-%m-%d %H:%M')}",
        "",
    ]
    if strategy_adjustment_md and strategy_adjustment_md.strip():
        parts.extend([strategy_adjustment_md.strip(), "", "---", ""])
    if market_llm:
        parts.extend(
            [
                "## LLM 短线复盘与操作建议",
                "",
                market_llm,
                "",
                "---",
                "",
            ]
        )
    parts.extend(
        [
        "## 附录 · Layer 1 · 市场情绪定位",
        "",
        f"**阶段：{emotion.phase_label}**（`{emotion.phase}`）",
        "",
        f"- 上涨：**{stats.get('up_count', '—')}**  "
        f"下跌：**{stats.get('down_count', '—')}**  "
        f"上涨占比：{stats.get('up_ratio', '—')}",
        f"- 涨停：**{stats.get('limit_up_count', '—')}**  "
        f"跌停：**{stats.get('limit_down_count', '—')}**",
        f"- **明日预期**：{emotion.tomorrow_hint}",
        f"- **仓位纪律**：{emotion.position_advice}",
        "",
        "## 附录 · Layer 2 · 热点主线 & 连板梯队",
        "",
        "### 板块",
        "",
        *sector_lines,
        "",
        "### 热度前20（优先同花顺）",
        "",
        *hot_lines,
        "",
        "### 连板天梯",
        "",
        *ladder_lines,
        "",
        "## 附录 · Layer 3 · 短线共振评分（程序）",
        "",
        weight_line,
        "（高炸板环境已做风险扣分，见 LLM 段 risk_environment）",
        "",
        *_format_score_table(
            scores, top_n, light_test=light_test, strong_attack=strong_attack
        ),
        "",
        "## 附录 · Layer 4 · review_log 对照",
        "",
        *_layer4_from_review_log(scores),
        "",
        ]
    )
    if stock_sections:
        parts.extend(["### 个股补充归因", ""])
        parts.extend(stock_sections)
    parts.append("---")
    parts.append("")
    parts.append(
        "*闭环建议：每日预测 → 次日验证（`--daily-picks-validate`）→ "
        "周度回看评分维度胜率。*"
    )
    return "\n".join(parts)


def fetch_short_term_stock_data(
    config: Optional[Config] = None,
    *,
    fetcher: Optional[DataFetcherManager] = None,
    bar_date: Optional[str] = None,
    force_refresh: bool = False,
) -> Path:
    """仅补全个股 skill 数据（跟踪池含 HTML 全页），不评分、不调 LLM、不写报告。"""
    cfg = config or get_config()
    fetcher = fetcher or DataFetcherManager()
    if bar_date:
        bar_date = bar_date.strip()[:10]
    else:
        bar_date = get_effective_trading_date("cn").strftime("%Y-%m-%d")

    limit_n = int(getattr(cfg, "short_term_limit_pool_n", 30))
    cache_market = getattr(cfg, "short_term_cache_market", True)

    hot_n = int(getattr(cfg, "short_term_hot_stocks_n", 20))
    snap, _ = get_or_fetch_market_snapshot(
        fetcher,
        bar_date,
        limit_pool_n=limit_n,
        hot_stocks_n=hot_n,
        sector_n=8,
        use_live_market_stats=False,
        force_refresh=force_refresh,
        cache_enabled=cache_market,
        config=cfg,
    )
    limit_rows: List[Dict[str, Any]] = list(snap.get("limit_up_pool") or [])
    hot_rows: List[Dict[str, Any]] = list(snap.get("hot_stocks") or [])

    pool = [
        p
        for p in load_track_pool(persist_migration=False)
        if str(p.get("status")) in ACTIVE_TRACK_STATUSES
    ]
    candidates = _build_candidates(pool, limit_rows, hot_rows, max_hot_extra=hot_n)
    pool_codes = {
        normalize_stock_code(str(p.get("code") or "")) for p in pool if p.get("code")
    }

    from src.services.short_term_stock_data_cache import prefetch_short_term_stock_data

    prefetch_short_term_stock_data(
        candidates,
        bar_date,
        track_pool_codes=pool_codes,
        force_refresh=force_refresh,
    )
    from src.services.short_term_stock_data_cache import stock_data_dir

    return stock_data_dir(bar_date)


def daily_run(
    config: Optional[Config] = None,
    *,
    fetcher: Optional[DataFetcherManager] = None,
    bar_date: Optional[str] = None,
    report_date: Optional[str] = None,
    force_refresh_market: bool = False,
    force_refresh_scores: bool = False,
    skip_llm: bool = False,
) -> Path:
    """短线复盘主入口。

    Args:
        bar_date: 行情基准日 YYYY-MM-DD（默认当前有效交易日）。
        report_date: 报告/JSON 文件名日期（默认今天）。
    """
    cfg = config or get_config()
    fetcher = fetcher or DataFetcherManager()
    today = report_date or datetime.now(_CN_TZ).strftime("%Y-%m-%d")
    if bar_date:
        bar_date = bar_date.strip()[:10]
    else:
        bar_date = get_effective_trading_date("cn").strftime("%Y-%m-%d")

    limit_n = int(getattr(cfg, "short_term_limit_pool_n", 30))
    hot_n = int(getattr(cfg, "short_term_hot_stocks_n", 20))
    top_n = int(getattr(cfg, "short_term_top_alerts", 10))

    cache_market = getattr(cfg, "short_term_cache_market", True)
    cache_scores = getattr(cfg, "short_term_cache_scores", True)
    if force_refresh_market:
        force_refresh_scores = True

    logger.info("[ShortTerm] 开始短线复盘 bar=%s", bar_date)

    if getattr(cfg, "ths_realtime_news_auto_on_short_term_review", True):
        try:
            from src.services.stock_news_fallback import maybe_refresh_ths_realtime_news

            if maybe_refresh_ths_realtime_news(cfg):
                logger.info("[ShortTerm] 已刷新同花顺 7×24 快讯库")
        except Exception as exc:
            logger.warning("[ShortTerm] 同花顺快讯刷新跳过: %s", exc)

    effective = get_effective_trading_date("cn").strftime("%Y-%m-%d")
    use_live_stats = bar_date >= effective

    snap, snap_source = get_or_fetch_market_snapshot(
        fetcher,
        bar_date,
        limit_pool_n=limit_n,
        hot_stocks_n=hot_n,
        sector_n=8,
        use_live_market_stats=use_live_stats,
        force_refresh=force_refresh_market,
        cache_enabled=cache_market,
        config=cfg,
    )
    limit_rows: List[Dict[str, Any]] = list(snap.get("limit_up_pool") or [])
    hot_rows: List[Dict[str, Any]] = list(snap.get("hot_stocks") or [])
    emotion = build_emotion_from_snapshot(
        market_stats=snap.get("market_stats"),
        limit_rows=limit_rows,
    )
    rankings = sector_dict_to_tuple(snap.get("sector_rankings"))
    logger.info(
        "[ShortTerm] 大盘数据 source=%s 涨停池=%d 热榜=%d",
        snap_source,
        len(limit_rows),
        len(hot_rows),
    )

    hot_inds: Set[str] = set()
    for row in (emotion.limit_pool_summary.get("top_industries") or []):
        name = str(row.get("name") or "").strip()
        if name and name != "未知":
            hot_inds.add(name)

    pool = [
        p
        for p in load_track_pool(persist_migration=False)
        if str(p.get("status")) in ACTIVE_TRACK_STATUSES
    ]
    candidates = _build_candidates(pool, limit_rows, hot_rows, max_hot_extra=hot_n)
    logger.info("[ShortTerm] 评分标的 %d 只", len(candidates))

    pool_codes = {
        normalize_stock_code(str(p.get("code") or "")) for p in pool if p.get("code")
    }

    data_first = getattr(cfg, "short_term_data_first", True)
    if data_first:
        from src.services.short_term_stock_data_cache import ensure_short_term_stock_data

        ensure_short_term_stock_data(
            candidates,
            bar_date,
            track_pool_codes=pool_codes,
            force_refresh=force_refresh_scores or force_refresh_market,
        )

    fp = candidates_fingerprint(candidates)
    scores = None
    scores_fresh = False
    if cache_scores and not force_refresh_scores:
        scores = load_scores_cache(bar_date, fingerprint=fp)
    if scores is None:
        scores = score_universe(
            candidates,
            fetcher=fetcher,
            config=cfg,
            limit_pool_rows=limit_rows,
            hot_industries=hot_inds,
            bar_date=bar_date,
        )
        scores_fresh = True

    risk_adj = getattr(cfg, "short_term_risk_adjustment", True)
    max_bomb = float(getattr(cfg, "short_term_max_bomb_deduction", 5.0))
    scores, penalty = apply_risk_score_adjustment(
        scores,
        emotion,
        enabled=risk_adj,
        max_bomb_deduction=max_bomb,
    )
    scores.sort(key=lambda s: s.total, reverse=True)
    if cache_scores and scores_fresh:
        save_scores_cache(bar_date, fingerprint=fp, scores=scores)

    track_pool_scores = [s for s in scores if s.code in pool_codes]
    track_pool_scores.sort(key=lambda x: x.total, reverse=True)

    pool_by_code = {
        normalize_stock_code(str(p.get("code") or "")): p for p in pool if p.get("code")
    }
    from src.services.short_term_stock_data_cache import (
        load_stock_data_snapshot,
        skill_data_for_llm,
    )
    lp_index = {normalize_stock_code(str(r.get("code") or "")): r for r in limit_rows if r.get("code")}
    hot_index = {normalize_stock_code(str(r.get("code") or "")): r for r in hot_rows if r.get("code")}

    row_cache: Dict[str, Dict[str, Any]] = {}

    def build_enriched_row(score: Any) -> Dict[str, Any]:
        cached = row_cache.get(score.code)
        if cached:
            return cached
        item = pool_by_code.get(score.code) or {}
        pool_meta = (
            {
                "status": item.get("status"),
                "entry_reason": item.get("entry_reason"),
                "expected_period": item.get("expected_period"),
            }
            if item
            else None
        )
        snap_row = load_stock_data_snapshot(bar_date, score.code)
        skill = skill_data_for_llm(snap_row)
        row = _score_row_for_llm(
            score,
            pool_meta=pool_meta,
            limit_pool_index=lp_index,
            hot_stock_index=hot_index,
            skill_snapshot=skill,
        )
        row_cache[score.code] = row
        return row

    all_enriched_rows = _sort_candidate_rows_for_llm([build_enriched_row(s) for s in scores])
    track_pool_enriched = [row for row in all_enriched_rows if str(row.get("code") or "") in pool_codes]

    strong_attack = int(getattr(cfg, "short_term_strong_attack", 72))
    light_test = int(getattr(cfg, "short_term_light_test", 52))
    observe = int(getattr(cfg, "short_term_observe", 50))
    weights = resolve_short_term_weights(cfg)
    weight_line = (
        "权重："
        f"资金 {weights['capital_flow']:.0f}% · "
        f"情绪/位置 {weights['emotion_position']:.0f}% · "
        f"筹码 {weights['chip']:.0f}% · "
        f"技术 {weights['technical']:.0f}% · "
        f"催化 {weights['catalyst']:.0f}%"
    )
    emotion_dict = emotion.to_dict()
    participation_mode = str(
        emotion_dict.get("participation_mode")
        or getattr(emotion, "participation_mode", "full")
    )
    phase = str(emotion_dict.get("phase") or getattr(emotion, "phase", "") or "")
    phase_label = str(
        emotion_dict.get("phase_label") or getattr(emotion, "phase_label", "") or ""
    )
    limit_summary = (
        emotion_dict.get("limit_pool_summary")
        or getattr(emotion, "limit_pool_summary", None)
        or {}
    )
    broken_rate = (
        limit_summary.get("broken_rate") if isinstance(limit_summary, dict) else None
    )

    trading_framework = (
        emotion_dict.get("trading_framework")
        or getattr(emotion, "trading_framework", None)
    )
    strategy_state = None
    strategy_adjustment_md = ""
    strategy_explanation: Optional[Dict[str, Any]] = None
    if getattr(cfg, "short_term_strategy_adjust_enabled", True):
        try:
            from src.modules.strategy_adjuster import (
                adjust_candidate_rows,
                compute_strategy_adjustments,
                enforce_relay_cap_on_selection,
                static_fallback_section,
            )

            pos_caps = (trading_framework or {}).get("position_caps") or {}
            strategy_state = compute_strategy_adjustments(
                phase=phase,
                phase_label=phase_label,
                participation_mode=participation_mode,
                broken_rate=broken_rate,
                bar_date=bar_date,
                base_max_total_position_pct=int(
                    pos_caps.get("max_total_position_pct") or 20
                ),
                base_max_single_position_pct=int(
                    pos_caps.get("max_single_position_pct") or 10
                ),
            )
            all_enriched_rows = _sort_candidate_rows_for_llm(
                adjust_candidate_rows(all_enriched_rows, strategy_state)
            )
            track_pool_enriched = [
                row
                for row in all_enriched_rows
                if str(row.get("code") or "") in pool_codes
            ]
        except Exception as exc:
            logger.warning(
                "[ShortTerm] 策略自适应失败，降级静态规则: %s", exc, exc_info=True
            )
            strategy_adjustment_md = static_fallback_section(
                phase_label=phase_label,
                phase=phase,
                participation_mode=participation_mode,
                reason=str(exc),
            )
    elif not getattr(cfg, "short_term_strategy_adjust_enabled", True):
        from src.modules.strategy_adjuster import static_fallback_section

        strategy_adjustment_md = static_fallback_section(
            phase_label=phase_label,
            phase=phase,
            participation_mode=participation_mode,
            reason="SHORT_TERM_STRATEGY_ADJUST_ENABLED=false",
        )

    eligible_scores = [s for s in scores if s.total >= light_test]
    score_rows_top = all_enriched_rows[:top_n]
    eligible_market_rows = [
        row for row in all_enriched_rows if float(row.get("total") or 0.0) >= light_test
    ]
    fallback_market_rows = all_enriched_rows[:3]
    eligible_track_pool_rows = [
        row for row in track_pool_enriched if float(row.get("total") or 0.0) >= light_test
    ]
    fallback_track_pool_rows = track_pool_enriched[:3]
    llm_fallback_mode = not eligible_scores
    candidate_universe_rows = all_enriched_rows if llm_fallback_mode else eligible_market_rows
    candidate_universe_buckets = _build_candidate_type_buckets(
        candidate_universe_rows,
        per_bucket_limit=max(4, top_n),
    )
    available_candidate_types = [
        item["type"] for item in (candidate_universe_buckets.get("summary") or []) if item.get("count")
    ]
    min_distinct_candidate_types = 2 if len(available_candidate_types) >= 2 else 1
    selected_candidate_rows = _pick_diverse_candidate_rows(
        candidate_universe_rows,
        max_n=top_n,
        min_distinct_types=min_distinct_candidate_types,
    )
    if strategy_state is not None:
        selected_candidate_rows = enforce_relay_cap_on_selection(
            selected_candidate_rows, strategy_state
        )
    selected_candidate_buckets = _build_candidate_type_buckets(selected_candidate_rows)

    from src.services.short_term_trading_framework import max_recommendations_for_mode

    max_recommendations = int(
        (trading_framework or {}).get("max_recommendations")
        or max_recommendations_for_mode(participation_mode, top_n)
    )
    if strategy_state is not None:
        max_recommendations = min(max_recommendations, strategy_state.max_recommendations)
        if isinstance(trading_framework, dict):
            trading_framework = dict(trading_framework)
            trading_framework["max_recommendations"] = strategy_state.max_recommendations
            trading_framework["max_relay_in_pool"] = strategy_state.max_relay_in_pool
            trading_framework["prefer_low_absorb_ratio"] = (
                strategy_state.prefer_low_absorb_ratio
            )
            caps = dict(trading_framework.get("position_caps") or {})
            caps["max_total_position_pct"] = strategy_state.max_total_position_pct
            caps["max_single_position_pct"] = strategy_state.max_single_position_pct
            trading_framework["position_caps"] = caps
            emotion_dict["trading_framework"] = trading_framework

    recommendation_target_n = min(top_n, len(selected_candidate_rows), max_recommendations)

    if strategy_state is not None and not strategy_adjustment_md:
        try:
            from src.modules.strategy_adjuster import persist_strategy_state

            strategy_explanation = persist_strategy_state(
                strategy_state,
                selected_candidate_rows=selected_candidate_rows,
                recommendation_target_n=recommendation_target_n,
            )
            strategy_adjustment_md = str(
                strategy_explanation.get("markdown") or ""
            )
        except Exception as exc:
            logger.warning(
                "[ShortTerm] 策略说明落盘失败（不影响报告）: %s", exc, exc_info=True
            )
            from src.modules.strategy_adjuster import static_fallback_section

            strategy_adjustment_md = static_fallback_section(
                phase_label=phase_label,
                phase=phase,
                participation_mode=participation_mode,
                reason=str(exc),
            )

    context = {
        "date": today,
        "bar_date": bar_date,
        "emotion": emotion_dict,
        "trading_framework": trading_framework,
        "review_log_summary": _review_log_summary_for_llm(scores),
        "sector_rankings": snap.get("sector_rankings"),
        "sector_rankings_available": rankings is not None,
        "scores_top": score_rows_top,
        "hot_stocks": hot_rows[:hot_n],
        "track_pool_scores": track_pool_enriched,
        "eligible_market_candidates": eligible_market_rows,
        "eligible_track_pool_scores": eligible_track_pool_rows,
        "fallback_relative_strong_market": fallback_market_rows,
        "fallback_relative_strong_track_pool": fallback_track_pool_rows,
        "relative_strong_market": fallback_market_rows,
        "relative_strong_track_pool": fallback_track_pool_rows,
        "selected_candidate_rows": selected_candidate_rows,
        "selected_candidate_buckets": selected_candidate_buckets["buckets"],
        "selected_candidate_bucket_summary": selected_candidate_buckets["summary"],
        "recommendation_target_n": recommendation_target_n,
        "candidate_universe_bucket_summary": candidate_universe_buckets["summary"],
        "score_thresholds": {
            "strong_attack": strong_attack,
            "light_test": light_test,
            "observe": observe,
            "alert": light_test,
            "aggressive": strong_attack,
            "trial": light_test,
            "watch_min": observe,
        },
        "score_weights": weights,
        "risk_environment": build_risk_environment(
            emotion_dict,
            risk_adjustment_enabled=risk_adj,
            score_penalty_applied=penalty,
        ),
        "strategy_adjustments": strategy_state.to_dict() if strategy_state else None,
        "strategy_explanation": strategy_explanation,
        "recommendation_constraints": {
            "light_test_min_score": light_test,
            "strong_attack_min_score": strong_attack,
            "eligible_market_count": len(eligible_market_rows),
            "eligible_track_pool_count": len(eligible_track_pool_rows),
            "fallback_mode": llm_fallback_mode,
            "participation_mode": participation_mode,
            "max_recommendations": max_recommendations,
            "max_relay_in_pool": (
                strategy_state.max_relay_in_pool if strategy_state else None
            ),
            "prefer_low_absorb_ratio": (
                strategy_state.prefer_low_absorb_ratio if strategy_state else None
            ),
            "referenced_lessons": (
                strategy_state.referenced_lessons if strategy_state else []
            ),
            "strategy_adjustment_explain": (
                strategy_state.explain_brief() if strategy_state else ""
            ),
            "allow_empty_recommendations": False,
            "available_candidate_types": available_candidate_types,
            "min_distinct_candidate_types": min_distinct_candidate_types,
            "candidate_type_rule": (
                "若 available_candidate_types >= 2，则推荐表必须至少混合两种票型；"
                "禁止全部写成同一种票型。"
            ),
            "track_pool_usage_rule": (
                "跟踪池/持仓信息只能作为候选来源，不能写进类型判断或核心理由；"
                "核心理由必须来自客观市场信号。"
            ),
            "fallback_action_rule": (
                "若 eligible_* 为空，推荐表仍最多可给出 10 只，但动作/仓位必须更保守"
                "（极轻仓观察/轻仓低吸试错），禁止出现“加仓”“适度加仓”“可重仓”。"
            ),
            "emotion_participation_rule": (
                "empty_or_minimal：最多 5 只极轻仓≤3%，禁接力追高；"
                "light_only：最多 7 只，总仓≤20% 单票≤10% 禁中后排；"
                "full（主升）：最多 10 只，须满足 trading_framework.win_rate_filters。"
            ),
            "risk_control_rule": (
                "止损 -1.5% 必执行；止盈 +8%~+10%；炸板率>50% 禁中后排接力。"
            ),
            "primary_play_style": (trading_framework or {}).get("primary_play_style"),
            "table_must_include_play_style_column": True,
        },
    }
    market_llm = None
    run_llm = not skip_llm and getattr(cfg, "short_term_use_llm", True)
    if run_llm and data_first:
        from src.services.short_term_stock_data_cache import stock_data_readiness

        tp_ready = stock_data_readiness(
            bar_date, sorted(pool_codes), require_html=False
        )
        if tp_ready["missing_codes"]:
            logger.warning(
                "[ShortTerm] 跟踪池数据未齐，跳过 LLM 推荐 missing=%s",
                tp_ready["missing_codes"],
            )
            run_llm = False
    if run_llm:
        market_llm = run_short_term_review_llm(
            context,
            current_date=today,
            review_date=bar_date,
            config=cfg,
        )
        market_llm = _normalize_trigger_prices(market_llm)

    stock_sections: List[str] = []

    md_report = build_markdown_report(
        today=today,
        bar_date=bar_date,
        emotion=emotion,
        sector_lines=_format_sector_block(rankings),
        hot_lines=_format_hot_stocks_block(hot_rows, max_n=hot_n),
        ladder_lines=_format_ladder(emotion.limit_pool_summary),
        scores=scores,
        market_llm=market_llm,
        stock_sections=stock_sections,
        top_n=top_n,
        weight_line=weight_line,
        light_test=light_test,
        strong_attack=strong_attack,
        strategy_adjustment_md=strategy_adjustment_md,
    )

    payload = {
        "date": today,
        "bar_date": bar_date,
        "market_snapshot_source": snap_source,
        "market_snapshot_fetched_at": snap.get("fetched_at"),
        "hot_stocks": hot_rows,
        "emotion": emotion.to_dict(),
        "scores": [s.to_dict() for s in scores],
        "market_llm": market_llm,
        "stock_attributions": stock_sections,
    }
    json_path = _short_term_data_dir() / f"{bar_date}.json"
    json_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    reports_dir = _repo_root() / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    # 报告文件名用 report_date（today），避免 bar_date=昨日 时覆盖昨日报告
    report_stamp = today.replace("-", "")
    out_path = reports_dir / f"short_term_review_{report_stamp}.md"
    out_path.write_text(md_report, encoding="utf-8")
    logger.info("[ShortTerm] 已保存 %s / %s", out_path, json_path)

    if getattr(cfg, "short_term_auto_lessons", True):
        try:
            from src.services.strategy_lessons import run_after_short_term_review

            lesson = run_after_short_term_review(
                bar_date=bar_date,
                report_path=out_path,
                config=cfg,
            )
            if lesson:
                logger.info(
                    "[ShortTerm] 策略教训已入库 id=%s date=%s",
                    lesson.get("id"),
                    lesson.get("date"),
                )
        except Exception as exc:
            logger.warning("[ShortTerm] 策略教训生成失败（不影响报告）: %s", exc)

    return out_path


class ShortTermAgent:
    """薄封装，供脚本或后续 API 调用。"""

    def __init__(self, config: Optional[Config] = None) -> None:
        self.config = config or get_config()

    def run(self) -> Path:
        return daily_run(self.config)
