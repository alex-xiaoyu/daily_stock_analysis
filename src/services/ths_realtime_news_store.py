# -*- coding: utf-8 -*-
"""同花顺实时快讯本地落盘（data/ths_realtime_news.json）。"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Sequence

from data_provider.base import normalize_stock_code
from data_provider.ths_realtime_news import fetch_ths_realtime_news
from src.search_service import SearchResponse, SearchResult

logger = logging.getLogger(__name__)

_REPO = Path(__file__).resolve().parents[2]
DEFAULT_STORE_PATH = _REPO / "data" / "ths_realtime_news.json"
DEFAULT_MAX_ITEMS = 800


def _now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def load_store(path: Optional[Path] = None) -> Dict[str, Any]:
    p = path or DEFAULT_STORE_PATH
    if not p.is_file():
        return {"version": 1, "updated_at": None, "items": []}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("[THSNewsStore] 读取失败: %s", exc)
        return {"version": 1, "updated_at": None, "items": []}
    if not isinstance(data, dict):
        return {"version": 1, "updated_at": None, "items": []}
    if not isinstance(data.get("items"), list):
        data["items"] = []
    return data


def save_store(data: Dict[str, Any], path: Optional[Path] = None) -> Path:
    p = path or DEFAULT_STORE_PATH
    p.parent.mkdir(parents=True, exist_ok=True)
    payload = dict(data)
    payload["version"] = 1
    payload["updated_at"] = _now_iso()
    p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def merge_items(
    existing: List[Dict[str, Any]],
    new_items: Sequence[Dict[str, Any]],
    *,
    max_items: int = DEFAULT_MAX_ITEMS,
    enrich: bool = True,
) -> List[Dict[str, Any]]:
    """按 seq 去重合并，保留最新 max_items 条；可选规则 enrich。"""
    by_key: Dict[str, Dict[str, Any]] = {}
    for item in list(existing) + list(new_items):
        key = str(item.get("seq") or item.get("id") or "")
        if not key:
            key = f"{item.get('title')}:{item.get('published_at')}"
        by_key[key] = item

    def _sort_key(it: Dict[str, Any]) -> str:
        return str(it.get("published_at") or "")

    merged = sorted(by_key.values(), key=_sort_key, reverse=True)
    merged = merged[: max(1, max_items)]
    if enrich:
        merged = _maybe_enrich_items(merged)
    return merged


def _maybe_enrich_items(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    try:
        from src.config import get_config

        cfg = get_config()
        if not getattr(cfg, "ths_news_enrich_enabled", True):
            return items
        from src.services.ths_news_enrich import enrich_items_batch

        return enrich_items_batch(items)
    except Exception as exc:
        logger.debug("[THSNewsStore] enrich skipped: %s", exc)
        return items


def run_fetch_and_store(
    *,
    max_pages: int = 2,
    max_items: int = DEFAULT_MAX_ITEMS,
    path: Optional[Path] = None,
) -> Dict[str, Any]:
    """拉取同花顺 API 并合并写入 JSON。"""
    new_items = fetch_ths_realtime_news(max_pages=max_pages)
    store = load_store(path)
    merged = merge_items(store.get("items") or [], new_items, max_items=max_items)
    store["items"] = merged
    store["max_items"] = max_items
    store["fetch_meta"] = {
        "pages": max_pages,
        "fetched_count": len(new_items),
        "total_count": len(merged),
    }
    out_path = save_store(store, path)
    logger.info("[THSNewsStore] 已写入 %s（共 %s 条）", out_path, len(merged))
    return store


def _parse_published(s: Optional[str]) -> Optional[datetime]:
    if not s:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    return None


def filter_items_for_stock(
    stock_code: str,
    stock_name: str = "",
    *,
    max_items: int = 10,
    max_age_hours: int = 48,
    path: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    """从本地库筛选与个股相关的快讯。"""
    code = normalize_stock_code(stock_code)
    name = (stock_name or "").strip()
    store = load_store(path)
    items: List[Dict[str, Any]] = list(store.get("items") or [])
    if not items:
        return []

    cutoff = datetime.now() - timedelta(hours=max(1, max_age_hours))
    matched: List[Dict[str, Any]] = []
    name_pat = re.compile(re.escape(name), re.I) if len(name) >= 2 else None

    for item in items:
        pub = _parse_published(item.get("published_at"))
        if pub and pub < cutoff:
            continue
        hit = False
        for s in item.get("stocks") or []:
            if str(s.get("code") or "") == code:
                hit = True
                break
        if not hit and name_pat:
            blob = f"{item.get('title') or ''} {item.get('digest') or ''}"
            if name_pat.search(blob):
                hit = True
        if hit:
            matched.append(item)

    matched.sort(key=lambda x: str(x.get("published_at") or ""), reverse=True)
    return matched[:max_items]


def get_headlines_since_bar_close(
    bar_date: str,
    *,
    limit: int = 30,
    path: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    """``bar_date`` 日 A 股收盘（15:00）至今的快讯，供休市/周末消息面 overlay。"""
    bd = (bar_date or "").strip()[:10]
    if not bd:
        return []
    try:
        cutoff = datetime.strptime(f"{bd} 15:00", "%Y-%m-%d %H:%M")
    except ValueError:
        return []

    store = load_store(path)
    matched: List[Dict[str, Any]] = []
    for item in store.get("items") or []:
        if not isinstance(item, dict):
            continue
        pub = _parse_published(item.get("published_at"))
        if pub and pub >= cutoff:
            matched.append(item)
    matched.sort(key=lambda x: str(x.get("published_at") or ""), reverse=True)
    if limit and limit > 0:
        return matched[:limit]
    return matched


def get_recent_headlines(
    *,
    limit: int = 12,
    max_age_hours: int = 24,
    path: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    """全市场最近快讯（不按股筛选）。"""
    rows = get_headlines_within_hours(max_age_hours=max_age_hours, path=path)
    if limit and limit > 0:
        return rows[:limit]
    return rows


def get_headlines_within_hours(
    *,
    max_age_hours: int = 48,
    path: Optional[Path] = None,
    enrich: bool = True,
) -> List[Dict[str, Any]]:
    """最近 N 小时全市场快讯（时间倒序）。"""
    store = load_store(path)
    items: List[Dict[str, Any]] = list(store.get("items") or [])
    cutoff = datetime.now() - timedelta(hours=max(1, max_age_hours))
    out: List[Dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        pub = _parse_published(item.get("published_at"))
        if pub and pub < cutoff:
            continue
        out.append(item)
    out.sort(key=lambda x: str(x.get("published_at") or ""), reverse=True)
    if enrich:
        out = _maybe_enrich_items(out)
    return out


def get_headlines_for_practice(
    bar_date: str,
    *,
    max_age_hours: int = 48,
    path: Optional[Path] = None,
    enrich: bool = True,
    llm_fallback: bool = False,
) -> List[Dict[str, Any]]:
    """休市推荐：max(bar_close, now-48h) 至今快讯并 enrich。"""
    bd = (bar_date or "").strip()[:10]
    bar_cutoff: Optional[datetime] = None
    if bd:
        try:
            bar_cutoff = datetime.strptime(f"{bd} 15:00", "%Y-%m-%d %H:%M")
        except ValueError:
            bar_cutoff = None
    hour_cutoff = datetime.now() - timedelta(hours=max(1, max_age_hours))
    cutoff = bar_cutoff if bar_cutoff and bar_cutoff > hour_cutoff else hour_cutoff

    store = load_store(path)
    matched: List[Dict[str, Any]] = []
    for item in store.get("items") or []:
        if not isinstance(item, dict):
            continue
        pub = _parse_published(item.get("published_at"))
        if pub and pub >= cutoff:
            matched.append(item)
    matched.sort(key=lambda x: str(x.get("published_at") or ""), reverse=True)
    if not enrich:
        return matched
    from src.services.ths_news_enrich import enrich_items_batch, enrich_items_with_llm_fallback

    matched = enrich_items_batch(matched)
    if llm_fallback:
        matched = enrich_items_with_llm_fallback(matched)
    return matched


# ---------------------------------------------------------------------------
# 板块关键词新闻筛选（大盘 sector_news_drivers）
# ---------------------------------------------------------------------------

_DRIVER_TYPE_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("政策", ("政策", "国务院", "央行", "监管", "印发", "规划", "补贴", "发改委", "部委", "十四五", "指导意见")),
    ("业绩", ("业绩", "净利润", "营收", "预增", "预亏", "年报", "季报", "扭亏", "超预期", "下滑")),
    ("事件", ("中标", "收购", "重组", "事故", "立案", "停牌", "复牌", "制裁", "罢工", "爆炸", "火灾")),
    ("资金", ("北上", "北向", "主力", "净流入", "净流出", "融资", "加仓", "减仓", "ETF", "扫货")),
    ("行业动态", ("涨价", "扩产", "投产", "订单", "出口", "进口", "库存", "供需", "景气")),
)


def classify_driver_type(title: str, digest: str = "") -> str:
    """从标题/摘要推断驱动类型（规则，供结构化输出）。"""
    blob = f"{title} {digest}"
    for label, kws in _DRIVER_TYPE_RULES:
        if any(k in blob for k in kws):
            return label
    return "行业动态"


def expand_keywords_for_sector(sector_name: str) -> List[str]:
    """行业名 → 搜索关键词（长短语 + 核心词）。"""
    name = (sector_name or "").strip()
    if not name:
        return []
    kws: List[str] = []
    if "、" in name:
        kws.append(name.split("、")[0].strip())
    kws.append(name)
    # 去掉常见后缀取核心
    for suffix in ("制造业", "业", "行业", "产业"):
        if name.endswith(suffix) and len(name) > len(suffix) + 1:
            kws.append(name[: -len(suffix)])
    if len(name) >= 4:
        kws.append(name[:2])
    if len(name) >= 6:
        kws.append(name[2:4])
    out: List[str] = []
    seen: set[str] = set()
    for k in kws:
        k = k.strip()
        if len(k) >= 2 and k not in seen:
            seen.add(k)
            out.append(k)
    return out[:6]


def filter_items_by_keywords(
    sectors: Sequence[str],
    *,
    days: int = 3,
    max_per_sector: int = 5,
    path: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    """
    从同花顺本地库按板块关键词筛选最近 N 天新闻。

    返回每个板块的结构化驱动列表（供 sector_news_drivers）。
    """
    store = load_store(path)
    items: List[Dict[str, Any]] = list(store.get("items") or [])
    cutoff = datetime.now() - timedelta(days=max(1, days))
    recent: List[Dict[str, Any]] = []
    for item in items:
        pub = _parse_published(item.get("published_at"))
        if pub and pub < cutoff:
            continue
        recent.append(item)

    results: List[Dict[str, Any]] = []
    for sector in sectors:
        sector_name = str(sector or "").strip()
        if not sector_name:
            continue
        keywords = expand_keywords_for_sector(sector_name)
        if not keywords:
            continue
        patterns = [re.compile(re.escape(k), re.I) for k in keywords if len(k) >= 2]
        matched: List[Dict[str, Any]] = []
        for item in recent:
            blob = f"{item.get('title') or ''} {item.get('digest') or ''}"
            if not any(p.search(blob) for p in patterns):
                continue
            title = str(item.get("title") or "")
            digest = str(item.get("digest") or "")
            matched.append(
                {
                    "title": title,
                    "published_at": str(item.get("published_at") or ""),
                    "url": str(item.get("url") or ""),
                    "driver_type": classify_driver_type(title, digest),
                    "snippet": digest[:200] if digest else "",
                    "source": "ths_realtime",
                }
            )
        matched.sort(key=lambda x: str(x.get("published_at") or ""), reverse=True)
        drivers = matched[:max_per_sector]
        types = sorted({d["driver_type"] for d in drivers})
        results.append(
            {
                "sector": sector_name,
                "keywords_used": keywords,
                "drivers": drivers,
                "driver_types": types,
                "driver_count": len(drivers),
            }
        )
    return results


def build_sector_news_drivers(
    sector_rows: Sequence[Any],
    *,
    days: int = 3,
    max_per_sector: int = 5,
    index_keywords: Optional[Sequence[str]] = None,
    path: Optional[Path] = None,
) -> Dict[str, Any]:
    """构建 market_facts.sector_news_drivers（Top 板块 + 可选指数关键词）。"""
    names: List[str] = []
    for row in sector_rows:
        if isinstance(row, dict):
            n = str(row.get("name") or "").strip()
        else:
            n = str(row or "").strip()
        if n:
            names.append(n)

    sector_blocks = filter_items_by_keywords(
        names, days=days, max_per_sector=max_per_sector, path=path
    )
    # 附加 change_pct
    pct_map = {}
    for row in sector_rows:
        if isinstance(row, dict) and row.get("name"):
            try:
                pct_map[str(row["name"])] = float(row.get("change_pct"))
            except (TypeError, ValueError):
                pass
    for block in sector_blocks:
        if block["sector"] in pct_map:
            block["change_pct"] = pct_map[block["sector"]]

    idx_kws = list(index_keywords or ("上证指数", "创业板", "A股", "沪指"))
    index_news = filter_items_by_keywords(
        idx_kws, days=days, max_per_sector=6, path=path
    )

    has_any = any(b.get("driver_count", 0) > 0 for b in sector_blocks)
    return {
        "status": "ok" if has_any or index_news else "empty",
        "lookback_days": days,
        "source": "data/ths_realtime_news.json",
        "updated_at": load_store(path).get("updated_at"),
        "sectors": sector_blocks,
        "market_index_news": index_news,
    }


def search_news_by_keyword(
    keyword: str,
    *,
    days: int = 3,
    max_items: int = 8,
    path: Optional[Path] = None,
) -> Dict[str, Any]:
    """供 search_sector_news 工具：单关键词搜索。"""
    kw = (keyword or "").strip()
    if not kw:
        return {"status": "error", "error": "keyword 不能为空"}
    blocks = filter_items_by_keywords([kw], days=days, max_per_sector=max_items, path=path)
    block = blocks[0] if blocks else {"sector": kw, "drivers": [], "driver_count": 0}
    return {
        "status": "ok" if block.get("driver_count") else "empty",
        "keyword": kw,
        "lookback_days": days,
        "source": "ths_realtime",
        "drivers": block.get("drivers") or [],
        "driver_count": block.get("driver_count", 0),
    }


def store_age_seconds(path: Optional[Path] = None) -> Optional[float]:
    p = path or DEFAULT_STORE_PATH
    store = load_store(p)
    updated = store.get("updated_at")
    if not updated:
        return None
    try:
        dt = datetime.strptime(str(updated), "%Y-%m-%d %H:%M:%S")
        return (datetime.now() - dt).total_seconds()
    except ValueError:
        return None


def store_age_minutes(path: Optional[Path] = None) -> Optional[float]:
    age = store_age_seconds(path)
    if age is None:
        return None
    return age / 60.0


def run_fetch_if_stale(
    *,
    stale_minutes: Optional[float] = None,
    stale_seconds: Optional[float] = None,
    max_pages: int = 2,
    max_items: int = DEFAULT_MAX_ITEMS,
    path: Optional[Path] = None,
) -> bool:
    """超过 stale 阈值则拉取；返回是否执行了拉取。"""
    if stale_seconds is not None:
        threshold_sec = float(stale_seconds)
    else:
        threshold_sec = float(stale_minutes if stale_minutes is not None else 5.0) * 60.0

    age = store_age_seconds(path)
    if age is not None and age < threshold_sec:
        return False
    run_fetch_and_store(max_pages=max_pages, max_items=max_items, path=path)
    return True


def build_search_response_for_stock(
    stock_code: str,
    stock_name: str,
    *,
    max_items: int = 8,
    max_age_hours: int = 48,
    path: Optional[Path] = None,
    auto_fetch: bool = True,
    stale_minutes: float = 5.0,
) -> Optional[SearchResponse]:
    """供新闻兜底/Agent 使用：优先读本地库，必要时刷新。"""
    if auto_fetch:
        try:
            from src.services.ths_realtime_news_poller import (
                is_ths_realtime_news_poller_running,
            )

            if not is_ths_realtime_news_poller_running():
                stale_sec = float(stale_minutes) * 60.0 if stale_minutes else 300.0
                run_fetch_if_stale(stale_seconds=stale_sec, path=path)
        except Exception as exc:
            logger.warning("[THSNewsStore] 自动刷新失败: %s", exc)

    rows = filter_items_for_stock(
        stock_code,
        stock_name,
        max_items=max_items,
        max_age_hours=max_age_hours,
        path=path,
    )
    if not rows:
        return None

    code = normalize_stock_code(stock_code)
    results = [
        SearchResult(
            title=str(r.get("title") or ""),
            snippet=(str(r.get("digest") or ""))[:500],
            url=str(r.get("url") or ""),
            source="ths_realtime",
            published_date=str(r.get("published_at") or ""),
        )
        for r in rows
    ]
    return SearchResponse(
        query=f"{stock_name} {code} ths_realtime",
        results=results,
        provider="ths_realtime",
        success=True,
    )
