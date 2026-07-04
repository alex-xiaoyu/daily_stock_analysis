# -*- coding: utf-8 -*-
"""休市快讯：48h enrich 库 → 板块分组 → 链路/个股 → 注入次日推荐。"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from src.services.ths_news_enrich import (
    collect_linked_codes,
    enrich_items_batch,
    item_sector_sentiment,
)
from src.services.ths_realtime_news_store import expand_keywords_for_sector

_RE_TABLE_SECTOR = re.compile(
    r"\|\s*\d+\s*\|\s*\*\*([^*|]+?)\*\*",
    re.I,
)

_BEARISH_KWS: Tuple[str, ...] = (
    "立案",
    "处罚",
    "预亏",
    "亏损",
    "下滑",
    "暴跌",
    "事故",
    "停产",
    "限产",
    "监管",
    "降价",
    "减持",
    "警告",
    "风险提示",
    "约谈",
    "利空",
)

_BULLISH_KWS: Tuple[str, ...] = (
    "中标",
    "预增",
    "扭亏",
    "超预期",
    "补贴",
    "订单",
    "涨价",
    "扩产",
    "投产",
    "获批",
    "合作",
    "突破",
    "利好",
)


def extract_sectors_from_market_text(text: str, *, max_sectors: int = 12) -> List[str]:
    """从极致复盘摘要/正文提取主线板块（加权用，非唯一白名单）。"""
    body = (text or "").strip()
    if not body:
        return []

    seen: set[str] = set()
    out: List[str] = []

    def _add(name: str) -> None:
        n = re.sub(r"\s+", "", (name or "").strip())
        if len(n) < 2 or n in seen:
            return
        seen.add(n)
        out.append(n)

    for m in _RE_TABLE_SECTOR.finditer(body):
        _add(m.group(1))

    m_in = re.search(r"流入端[^：:\n]*[：:]([^\n【]+)", body)
    if m_in:
        chunk = m_in.group(1)
        for token in re.findall(r"[\u4e00-\u9fff]{2,10}", chunk):
            if token in (
                "累计",
                "涨幅",
                "亿元",
                "主力",
                "资金",
                "通信",
                "线缆",
                "生产",
                "供应",
                "热力",
                "安装",
                "建筑",
            ):
                continue
            _add(token)

    for m in re.finditer(r"([\u4e00-\u9fff]{2,8})(?:板块|概念)", body):
        _add(m.group(1))

    return out[: max(1, max_sectors)]


def classify_news_sentiment(
    title: str,
    digest: str = "",
    *,
    sector: str = "",
) -> str:
    """规则多空（测试/兼容）。"""
    from src.services.ths_news_enrich import enrich_news_item

    item = enrich_news_item({"title": title, "digest": digest, "stocks": []})
    if sector:
        sent = item_sector_sentiment(item, sector)
        if sent:
            return sent
    en = item.get("enrichment") or {}
    for imp in en.get("impacts") or []:
        if imp.get("sentiment") in ("bullish", "bearish"):
            return str(imp["sentiment"])
    return "neutral"


def _item_relevant(item: Dict[str, Any]) -> bool:
    en = item.get("enrichment") if isinstance(item.get("enrichment"), dict) else {}
    rel = str(en.get("relevance") or "")
    if rel in ("noise",):
        return False
    if rel in ("high", "macro"):
        return True
    if en.get("impacts") or en.get("linked_codes"):
        return True
    return bool(item.get("stocks"))


def _collect_sectors_from_items(items: Sequence[Dict[str, Any]]) -> List[str]:
    seen: Set[str] = set()
    order: List[str] = []
    for it in items:
        en = it.get("enrichment") if isinstance(it.get("enrichment"), dict) else {}
        for imp in en.get("impacts") or []:
            if not isinstance(imp, dict):
                continue
            sec = str(imp.get("sector") or "").strip()
            if sec and sec not in seen and sec != "宏观":
                seen.add(sec)
                order.append(sec)
    return order


def _sector_verdict(bull: int, bear: int, neutral: int) -> str:
    if bear >= 2 and bear > bull:
        return "净利空，不宜作方向一主攻"
    if bull >= 2 and bull > bear:
        return "净利好，可关注"
    if bear > bull:
        return "偏利空，须写风险提示并降仓"
    if bull > bear:
        return "偏利好，可结合盘面"
    if bull + bear + neutral > 0:
        return "中性/分歧，勿单凭上一交易日资金流入定论"
    return "休市无相关快讯"


def _pick_item_row(item: Dict[str, Any], sector: str) -> Dict[str, Any]:
    en = item.get("enrichment") if isinstance(item.get("enrichment"), dict) else {}
    sent = item_sector_sentiment(item, sector) or "neutral"
    imp = "low"
    for row in en.get("impacts") or []:
        if isinstance(row, dict) and str(row.get("sector") or "") == sector:
            imp = str(en.get("importance") or "medium")
            break
    linked = collect_linked_codes([item])
    return {
        "title": str(item.get("title") or ""),
        "published_at": str(item.get("published_at") or ""),
        "sentiment": sent,
        "importance": imp,
        "chain": list(en.get("chain") or [])[:4],
        "linked_codes": linked[:4],
        "reason": next(
            (
                str(r.get("reason") or "")
                for r in (en.get("impacts") or [])
                if isinstance(r, dict) and str(r.get("sector") or "") == sector
            ),
            "",
        ),
    }


def _sector_name_overlap(a: str, b: str) -> bool:
    a = re.sub(r"\s+", "", (a or "").strip())
    b = re.sub(r"\s+", "", (b or "").strip())
    if not a or not b:
        return False
    if a in b or b in a:
        return True
    if a[:2] == b[:2] and len(a) >= 2:
        return True
    from src.services.ths_news_enrich import expand_sector_keywords

    ka = set(expand_sector_keywords(a))
    kb = set(expand_sector_keywords(b))
    return bool(ka & kb)


def build_friday_weekend_collision(
    *,
    sector_top5: Optional[Sequence[Dict[str, Any]]] = None,
    sector_blocks: Optional[Sequence[Dict[str, Any]]] = None,
    priority_sectors: Optional[Sequence[str]] = None,
) -> List[str]:
    """
    周五板块资金流入 vs 周末 enrich 多空对撞（如：周五电力流入 vs 周末偏空 → 宜观察）。
    """
    lines: List[str] = []
    inflow_names: List[str] = []
    for row in sector_top5 or []:
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or row.get("sector") or "").strip()
        if name:
            inflow_names.append(name)

    pri = [str(s).strip() for s in (priority_sectors or []) if str(s).strip()]
    for block in sector_blocks or []:
        if not isinstance(block, dict):
            continue
        sector = str(block.get("sector") or "").strip()
        verdict = str(block.get("verdict") or "").strip()
        bear = int(block.get("bearish_count") or 0)
        bull = int(block.get("bullish_count") or 0)
        if not sector:
            continue
        friday_hit = any(_sector_name_overlap(sector, n) for n in inflow_names + pri)
        weekend_bearish = "净利空" in verdict or "偏空" in verdict or (
            bear > bull and bear >= 1
        )
        if friday_hit and weekend_bearish:
            lines.append(
                f"- **{sector}**：周五复盘资金偏流入/强势，但休市 enrich {verdict or '偏空'}"
                f"（利空白{bear}/利好{bull}）→ **宜观察降仓**，勿作方向一强攻；须引用具体利空标题"
            )
    return lines


def analyze_post_bar_news(
    items: Sequence[Dict[str, Any]],
    priority_sectors: Sequence[str],
    *,
    limit_pool_codes: Optional[Sequence[str]] = None,
    max_per_sentiment: int = 2,
    max_sectors_in_prompt: int = 10,
    sector_top5: Optional[Sequence[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    已 enrich 快讯 → 动态板块分组 → 利空优先 → 链路落到个股。
    """
    enriched = enrich_items_batch(items)
    sorted_items = sorted(
        [it for it in enriched if isinstance(it, dict) and it.get("title")],
        key=lambda x: str(x.get("published_at") or ""),
        reverse=True,
    )
    relevant = [it for it in sorted_items if _item_relevant(it)]

    dynamic_sectors = _collect_sectors_from_items(relevant)
    priority = [str(s).strip() for s in priority_sectors if str(s).strip()]
    sector_order: List[str] = []
    seen_sec: Set[str] = set()
    for s in priority + dynamic_sectors:
        if s not in seen_sec:
            seen_sec.add(s)
            sector_order.append(s)

    buckets: Dict[str, List[Dict[str, Any]]] = {s: [] for s in sector_order}
    macro_items: List[Dict[str, Any]] = []

    for item in relevant:
        en = item.get("enrichment") if isinstance(item.get("enrichment"), dict) else {}
        if str(en.get("relevance") or "") == "macro":
            macro_items.append(item)
            continue
        impacts = en.get("impacts") or []
        if not impacts:
            continue
        for imp in impacts:
            if not isinstance(imp, dict):
                continue
            sec = str(imp.get("sector") or "").strip()
            if not sec or sec == "宏观":
                continue
            buckets.setdefault(sec, []).append(item)

    sector_blocks: List[Dict[str, Any]] = []
    pool_set = {str(c).zfill(6)[-6:] for c in (limit_pool_codes or []) if str(c).strip()}

    for sector in sector_order:
        group = buckets.get(sector) or []
        if not group:
            continue
        bull_n = bear_n = neu_n = 0
        picks_by_sent: Dict[str, List[Dict[str, Any]]] = {
            "bearish": [],
            "bullish": [],
            "neutral": [],
        }
        for row in group:
            sent = item_sector_sentiment(row, sector) or "neutral"
            if sent == "bearish":
                bear_n += 1
            elif sent == "bullish":
                bull_n += 1
            else:
                neu_n += 1
            if sent == "neutral":
                continue
            if len(picks_by_sent[sent]) < max_per_sentiment:
                picks_by_sent[sent].append(_pick_item_row(row, sector))

        picks: List[Dict[str, Any]] = []
        for sent in ("bearish", "bullish", "neutral"):
            picks.extend(picks_by_sent[sent])
        if not picks:
            continue

        linked_in_pool: List[Dict[str, str]] = []
        for row in group:
            for lc in collect_linked_codes([row]):
                code = lc["code"]
                if pool_set and code in pool_set:
                    linked_in_pool.append(lc)

        sector_blocks.append(
            {
                "sector": sector,
                "bullish_count": bull_n,
                "bearish_count": bear_n,
                "neutral_count": neu_n,
                "verdict": _sector_verdict(bull_n, bear_n, neu_n),
                "items": picks[: max_per_sentiment * 2],
                "linked_codes_in_pool": linked_in_pool[:6],
                "priority": sector in priority,
            }
        )

    sector_blocks.sort(
        key=lambda b: (
            int(b.get("bearish_count") or 0) * 3
            + int(b.get("bullish_count") or 0)
            + int(bool(b.get("priority"))),
        ),
        reverse=True,
    )
    sector_blocks = sector_blocks[:max_sectors_in_prompt]

    all_linked = collect_linked_codes(relevant)
    news_hit: List[Dict[str, str]] = []
    news_avoid: List[Dict[str, str]] = []
    for item in relevant:
        en = item.get("enrichment") if isinstance(item.get("enrichment"), dict) else {}
        has_bear = any(
            isinstance(i, dict) and i.get("sentiment") == "bearish"
            for i in (en.get("impacts") or [])
        )
        for lc in collect_linked_codes([item]):
            code = lc["code"]
            if pool_set and code not in pool_set:
                continue
            if has_bear:
                if lc not in news_avoid:
                    news_avoid.append(lc)
            else:
                if lc not in news_hit:
                    news_hit.append(lc)

    return {
        "total_input": len(sorted_items),
        "relevant_count": len(relevant),
        "sectors_used": sector_order[:max_sectors_in_prompt],
        "priority_sectors": priority,
        "sector_blocks": sector_blocks,
        "macro_items": macro_items[:3],
        "news_hit_codes": news_hit[:12],
        "news_avoid_codes": news_avoid[:12],
        "must_cite_titles": [
            str(r.get("title") or "")
            for b in sector_blocks
            for r in (b.get("items") or [])
            if r.get("title")
        ][:15],
        "friday_weekend_collision": build_friday_weekend_collision(
            sector_top5=sector_top5,
            sector_blocks=sector_blocks,
            priority_sectors=priority,
        ),
    }


def format_analyzed_news_for_prompt(
    overlay: Dict[str, Any],
    analysis: Dict[str, Any],
) -> str:
    """格式化 Prompt：板块结论 + 链路 + 关联个股。"""
    bar = str(overlay.get("bar_date") or "").strip()
    as_of = str(overlay.get("as_of") or "").strip()
    total = int(analysis.get("total_input") or overlay.get("count") or 0)
    relevant = int(analysis.get("relevant_count") or 0)
    lookback = int(overlay.get("lookback_hours") or 48)

    lines = [
        f"【休市消息面 · 本地 THS 已 enrich】基准日 {bar} 收盘后 / 近 {lookback}h 至 {as_of}",
        f"（全量 {total} 条 → 相关 {relevant} 条；**利空优先**；每条方向须引用 ≥1 条下方标题，勿编造）：",
        "",
    ]

    blocks = analysis.get("sector_blocks") or []
    if not blocks:
        lines.append("（未筛到 A 股相关 enrich 快讯；勿硬编方向逻辑。）")
    else:
        for block in blocks:
            if not isinstance(block, dict):
                continue
            sector = str(block.get("sector") or "").strip()
            bull = int(block.get("bullish_count") or 0)
            bear = int(block.get("bearish_count") or 0)
            verdict = str(block.get("verdict") or "").strip()
            pri = "【主线】" if block.get("priority") else ""
            lines.append(
                f"### {pri}{sector}（利好 {bull} / 利空 {bear}）→ {verdict}"
            )
            pool_linked = block.get("linked_codes_in_pool") or []
            if pool_linked:
                names = ", ".join(
                    f"{x.get('code')} {x.get('name')}".strip() for x in pool_linked[:4]
                )
                lines.append(f"  - 链路落票（涨停池）: {names}")
            for row in block.get("items") or []:
                if not isinstance(row, dict):
                    continue
                sent = str(row.get("sentiment") or "neutral")
                sent_zh = {"bullish": "利好", "bearish": "利空", "neutral": "中性"}.get(
                    sent, "中性"
                )
                imp = str(row.get("importance") or "medium")
                pub = str(row.get("published_at") or "").strip()[:16]
                title = str(row.get("title") or "").strip()
                chain = row.get("chain") or []
                chain_s = " → ".join(str(c) for c in chain[:3]) if chain else ""
                extra = f" | 链路:{chain_s}" if chain_s else ""
                linked = row.get("linked_codes") or []
                if linked:
                    codes = ",".join(f"{x.get('code')}" for x in linked[:3])
                    extra += f" | 关联股:{codes}"
                lines.append(f"- [{sent_zh}/{imp} {pub}] {title}{extra}")
            lines.append("")

    hit = analysis.get("news_hit_codes") or []
    avoid = analysis.get("news_avoid_codes") or []
    if hit:
        lines.append("### 新闻链路 · 涨停池利好候选")
        for x in hit[:8]:
            lines.append(f"- {x.get('code')} {x.get('name')} ({x.get('link', 'direct')})")
        lines.append("")
    if avoid:
        lines.append("### 新闻链路 · 涨停池利空/回避")
        for x in avoid[:8]:
            lines.append(f"- {x.get('code')} {x.get('name')} — 须写进对应方向风险")
        lines.append("")

    macro = analysis.get("macro_items") or []
    if macro:
        lines.append("### 宏观（参考）")
        for row in macro[:3]:
            if not isinstance(row, dict):
                continue
            pub = str(row.get("published_at") or "").strip()[:16]
            title = str(row.get("title") or "").strip()
            lines.append(f"- [{pub}] {title}")
        lines.append("")

    collision = analysis.get("friday_weekend_collision") or []
    if collision:
        lines.append("### 周五资金 vs 周末 enrich 对撞（须写入对应方向风险/仓位）")
        lines.extend(collision)
        lines.append("")

    lines.append(
        "【硬规则】净利空板块勿作方向一主攻；利空须降仓或暂缓；"
        "核心逻辑/风险须引用上表具体标题；可优先选用「新闻链路·利好候选」或 sector_pairs 同板块成对。"
    )
    return "\n".join(lines).strip()
