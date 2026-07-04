# -*- coding: utf-8 -*-
"""短线复盘：按交易日 + 候选池缓存共振评分，仅 LLM 重跑时可跳过逐只拉数。"""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from src.services.short_term_scoring import ShortTermScore

logger = logging.getLogger(__name__)
_CN_TZ = timezone(timedelta(hours=8))
_CACHE_VERSION = 1


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def scores_cache_dir() -> Path:
    d = _repo_root() / "data" / "short_term_scores"
    d.mkdir(parents=True, exist_ok=True)
    return d


def scores_cache_path(bar_date: str) -> Path:
    return scores_cache_dir() / f"{bar_date.strip()[:10]}.json"


def candidates_fingerprint(candidates: List[Dict[str, str]]) -> str:
    parts = sorted(f"{c.get('code')}|{c.get('source', '')}" for c in candidates if c.get("code"))
    digest = hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()
    return digest[:16]


def load_scores_cache(
    bar_date: str,
    *,
    fingerprint: str,
) -> Optional[List[ShortTermScore]]:
    path = scores_cache_path(bar_date)
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if raw.get("cache_version") != _CACHE_VERSION:
            return None
        if raw.get("bar_date") != bar_date.strip()[:10]:
            return None
        if raw.get("candidates_fingerprint") != fingerprint:
            logger.info("[ShortTerm] 评分缓存候选池已变化，将重新计算")
            return None
        out: List[ShortTermScore] = []
        for item in raw.get("scores") or []:
            if not isinstance(item, dict):
                continue
            out.append(
                ShortTermScore(
                    code=str(item["code"]),
                    name=str(item.get("name") or item["code"]),
                    total=float(item.get("total") or 0),
                    tier=str(item.get("tier") or "C"),
                    breakdown=dict(item.get("breakdown") or {}),
                    signals=list(item.get("signals") or []),
                    source=str(item.get("source") or "track_pool"),
                )
            )
        if not out:
            return None
        logger.info(
            "[ShortTerm] 复用评分缓存 bar=%s n=%d（%s）",
            bar_date,
            len(out),
            raw.get("computed_at"),
        )
        return out
    except Exception as exc:
        logger.warning("[ShortTerm] 读取评分缓存失败: %s", exc)
        return None


def save_scores_cache(
    bar_date: str,
    *,
    fingerprint: str,
    scores: List[ShortTermScore],
) -> Path:
    path = scores_cache_path(bar_date)
    payload = {
        "cache_version": _CACHE_VERSION,
        "bar_date": bar_date.strip()[:10],
        "candidates_fingerprint": fingerprint,
        "computed_at": datetime.now(_CN_TZ).isoformat(timespec="seconds"),
        "scores": [s.to_dict() for s in scores],
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    logger.info("[ShortTerm] 评分已缓存 %s（%d 只）", path, len(scores))
    return path
