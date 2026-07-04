# -*- coding: utf-8 -*-
"""同花顺快讯 LLM enrich 兜底（仅处理规则 confidence=low 的条目）。"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Optional, Sequence

logger = logging.getLogger(__name__)

_LLM_PROMPT = """你是 A 股快讯结构化分析师。对下列快讯逐条输出 JSON 数组，不要 markdown。

每条输出字段：
- id: 与输入 id 一致
- relevance: high|low|noise
- importance: high|medium|low
- impacts: [{{sector, sentiment(bullish|bearish|neutral), stage, reason}}] 可多板块
- chain: 字符串数组，新闻→板块→传导
- linked_codes: 仅当输入已有关联股时使用，勿编造代码

输入：
{payload}

只输出 JSON 数组。"""


def _parse_json_array(text: str) -> List[Dict[str, Any]]:
    raw = (text or "").strip()
    if not raw:
        return []
    m = re.search(r"\[[\s\S]*\]", raw)
    if m:
        raw = m.group(0)
    try:
        data = json.loads(raw)
        return data if isinstance(data, list) else []
    except json.JSONDecodeError:
        return []


def llm_enrich_news_batch(
    items: Sequence[Dict[str, Any]],
    *,
    config: Any = None,
) -> List[Dict[str, Any]]:
    """LLM 批量 enrich；失败则原样返回。"""
    if not items:
        return []

    from src.config import get_config

    cfg = config or get_config()
    payload = []
    for it in items:
        payload.append(
            {
                "id": str(it.get("seq") or it.get("id") or ""),
                "title": str(it.get("title") or "")[:200],
                "digest": str(it.get("digest") or "")[:400],
                "stocks": it.get("stocks") or [],
            }
        )

    prompt = _LLM_PROMPT.format(payload=json.dumps(payload, ensure_ascii=False))
    max_tokens = int(getattr(cfg, "ths_news_llm_enrich_max_tokens", 1800))
    temperature = float(getattr(cfg, "ths_news_llm_enrich_temperature", 0.2))

    try:
        from src.analyzer import get_analyzer

        analyzer = get_analyzer()
        if not getattr(analyzer, "is_available", lambda: True)():
            return list(items)
        text = analyzer.generate_text(
            prompt,
            max_tokens=max_tokens,
            temperature=temperature,
        )
    except Exception as exc:
        logger.warning("[THSNewsLLM] call failed: %s", exc)
        return list(items)

    rows = _parse_json_array(text or "")
    by_id = {str(r.get("id") or ""): r for r in rows if isinstance(r, dict)}

    from datetime import datetime

    out: List[Dict[str, Any]] = []
    for it in items:
        key = str(it.get("seq") or it.get("id") or "")
        row = by_id.get(key)
        if not row:
            out.append(it)
            continue
        en = dict(it.get("enrichment") or {})
        en.update(
            {
                "version": 1,
                "relevance": str(row.get("relevance") or en.get("relevance") or "low"),
                "importance": str(row.get("importance") or en.get("importance") or "low"),
                "confidence": "high",
                "impacts": row.get("impacts") if isinstance(row.get("impacts"), list) else en.get("impacts", []),
                "chain": row.get("chain") if isinstance(row.get("chain"), list) else en.get("chain", []),
                "linked_codes": it.get("enrichment", {}).get("linked_codes")
                or [],
                "enriched_by": "llm",
                "enriched_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            }
        )
        out.append({**it, "enrichment": en})
    return out
