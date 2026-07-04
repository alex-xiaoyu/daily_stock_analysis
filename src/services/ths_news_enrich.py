# -*- coding: utf-8 -*-
"""同花顺快讯：规则 enrich（板块/多空/链路/个股）+ 可选 LLM 兜底。"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

ENRICH_VERSION = 2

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
    "饱和",
    "故障",
    "停运",
    "制裁",
    "爆炸",
    "火灾",
    "调查",
    "违规",
    "退市",
    "爆雷",
    "利空",
    "内卷",
    "劣质低价",
    "约谈",
    "成本上升",
    "成本承压",
    "亏损扩大",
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
    "创新高",
    "复苏",
    "利好",
    "扶持",
    "印发",
    "规划",
    "供应资格",
    "客流回暖",
)

_NOISE_KWS: Tuple[str, ...] = (
    "总统选举",
    "开始投票",
    "总理",
    "葬礼",
    "北约",
    "哥伦比亚",
    "捷克",
    "墨西哥",
    "投票站",
    "GDP环比",
)

_MACRO_KWS: Tuple[str, ...] = (
    "A股",
    "沪指",
    "上证",
    "创业板",
    "国务院",
    "央行",
    "证监会",
    "发改委",
    "工信部",
    "PMI",
)

# 行业词典（全市场，非仅复盘板块）
_SECTOR_LEXICON: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("电力", ("电力", "火电", "水电", "绿电", "绿证", "电网", "粤电力", "能建", "华电", "华银", "蒙电")),
    ("公用事业", ("公用事业", "燃气", "水务", "供热")),
    ("油气", ("油气", "石油", "原油", "油价", "天然气", "石化", "油田")),
    ("煤炭", ("煤炭", "煤矿", "焦煤", "煤业", "神华")),
    ("新能源", ("新能源", "锂电", "电池", "光伏", "风电", "储能", "充电桩")),
    ("汽车", ("汽车", "整车", "新能源车", "比亚迪", "特斯拉")),
    ("汽车零部件", ("零部件", "汽配", "轮胎", "底盘")),
    ("半导体", ("半导体", "芯片", "集成电路", "光刻", "存储")),
    ("通信", ("通信", "5G", "6G", "光模块", "算力", "AI")),
    ("军工", ("军工", "国防", "导弹", "航天")),
    ("医药", ("医药", "生物", "创新药", "医疗器械")),
    ("白酒", ("白酒", "酒饮料", "茅台", "五粮液")),
    ("航空机场", ("航空", "机场", "航司", "民航", "世界杯")),
    ("物流", ("物流", "快递", "航运", "货轮", "京东")),
    ("钢铁", ("钢铁", "钢材", "铁矿")),
    ("化工", ("化工", "化纤", "纯碱")),
    ("房地产", ("房地产", "地产", "香江控股", "商品房")),
    ("银行", ("银行", "信贷", "存款")),
    ("券商", ("券商", "证券")),
    ("建筑", ("建筑", "基建", "水泥", "铁路", "公路", "高铁")),
    ("环保", ("环保", "减排", "节能", "碳中和")),
    ("消费电子", ("消费电子", "苹果链", "手机")),
)

# 事件 → 多板块传导（产业链）
_CROSS_IMPACTS: Tuple[Tuple[Tuple[str, ...], Tuple[Tuple[str, str, str], ...]], ...] = (
    (
        ("原油", "油价", "霍尔木兹", "中东"),
        (
            ("油气", "bullish", "upstream"),
            ("煤炭", "bullish", "substitute"),
            ("电力", "bearish", "cost"),
            ("航空机场", "bearish", "cost"),
        ),
    ),
    (
        ("绿证", "绿电", "可再生能源"),
        (
            ("电力", "neutral", "structure"),
            ("新能源", "bullish", "policy"),
        ),
    ),
    (
        ("内卷", "劣质低价", "价格战"),
        (
            ("新能源", "bearish", "margin"),
            ("光伏", "bearish", "margin"),
            ("锂电", "bearish", "margin"),
        ),
    ),
)


def _blob(item: Dict[str, Any]) -> str:
    return f"{item.get('title') or ''} {item.get('digest') or ''}"


def _extract_direct_codes(item: Dict[str, Any]) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    for s in item.get("stocks") or []:
        if not isinstance(s, dict):
            continue
        code = str(s.get("code") or "").strip().zfill(6)[-6:]
        name = str(s.get("name") or "").strip()
        if len(code) == 6 and code.isdigit():
            out.append({"code": code, "name": name, "link": "direct"})
    return out


def _match_sectors_from_lexicon(blob: str) -> List[str]:
    matched: List[str] = []
    for sector, kws in _SECTOR_LEXICON:
        if any(k in blob for k in kws):
            matched.append(sector)
    return list(dict.fromkeys(matched))


def _score_sentiment(blob: str, sector: str = "") -> Tuple[str, int, int]:
    bear = sum(1 for k in _BEARISH_KWS if k in blob)
    bull = sum(1 for k in _BULLISH_KWS if k in blob)
    sec = sector or ""
    for triggers, impacts in _CROSS_IMPACTS:
        if not _cross_impact_triggered(blob, triggers):
            continue
        for imp_sec, sent, _stage in impacts:
            if imp_sec == sec or (sec and imp_sec in sec) or (sec and sec in imp_sec):
                if sent == "bearish":
                    bear += 2
                elif sent == "bullish":
                    bull += 2
    if bear > bull:
        return "bearish", bear, bull
    if bull > bear:
        return "bullish", bear, bull
    return "neutral", bear, bull


def _importance(item: Dict[str, Any], bear: int, bull: int) -> str:
    imp = str(item.get("importance") or "0").strip()
    if imp not in ("", "0"):
        return "high"
    if bear >= 2 or bull >= 2:
        return "high"
    if bear >= 1 or bull >= 1:
        return "medium"
    return "low"


def _is_noise(blob: str, has_stocks: bool) -> bool:
    if has_stocks:
        return False
    if any(k in blob for k in _MACRO_KWS):
        return False
    if any(k in blob for k in _NOISE_KWS):
        return True
    return False


def _is_macro_only(blob: str) -> bool:
    return "新闻联播" in blob and blob.count("、") > 8


def _cross_impact_triggered(blob: str, triggers: Tuple[str, ...]) -> bool:
    if any(t in blob for t in triggers):
        return True
    if "中东" in blob or "霍尔木兹" in blob:
        return any(k in blob for k in ("油", "原油", "油气", "天然气", "油价"))
    return False


def enrich_news_item(item: Dict[str, Any]) -> Dict[str, Any]:
    """单条快讯规则 enrich，写入 item['enrichment']。"""
    title = str(item.get("title") or "").strip()
    if not title:
        return item

    blob = _blob(item)
    linked = _extract_direct_codes(item)
    has_stocks = bool(linked)

    if _is_noise(blob, has_stocks):
        enrichment = {
            "version": ENRICH_VERSION,
            "relevance": "noise",
            "importance": "low",
            "confidence": "high",
            "impacts": [],
            "chain": [],
            "linked_codes": linked,
            "enriched_by": "rules",
            "enriched_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
        return {**item, "enrichment": enrichment}

    if _is_macro_only(blob):
        enrichment = {
            "version": ENRICH_VERSION,
            "relevance": "macro",
            "importance": "medium",
            "confidence": "high",
            "impacts": [{"sector": "宏观", "sentiment": "neutral", "stage": "index", "reason": "新闻联播汇总"}],
            "chain": [title[:40]],
            "linked_codes": linked,
            "enriched_by": "rules",
            "enriched_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
        return {**item, "enrichment": enrichment}

    sectors = _match_sectors_from_lexicon(blob)
    impacts: List[Dict[str, str]] = []
    chain: List[str] = [title[:60]]

    for triggers, cross in _CROSS_IMPACTS:
        if not _cross_impact_triggered(blob, triggers):
            continue
        chain.append(f"事件:{triggers[0]}")
        for imp_sec, sent, stage in cross:
            sent_v, b, u = _score_sentiment(blob, imp_sec)
            if sent != "neutral" or b or u:
                final = sent if sent != "neutral" else sent_v
            else:
                final = sent_v
            impacts.append(
                {
                    "sector": imp_sec,
                    "sentiment": final,
                    "stage": stage,
                    "reason": f"产业链传导({triggers[0]})",
                }
            )
            chain.append(f"{imp_sec}:{final}")

    for sec in sectors:
        sent, b, u = _score_sentiment(blob, sec)
        if not any(i["sector"] == sec for i in impacts):
            impacts.append(
                {
                    "sector": sec,
                    "sentiment": sent,
                    "stage": "direct",
                    "reason": "关键词/关联股命中",
                }
            )
            chain.append(f"{sec}:{sent}")

    if not impacts and any(k in blob for k in _MACRO_KWS):
        impacts.append({"sector": "宏观", "sentiment": "neutral", "stage": "index", "reason": "宏观关键词"})

    relevance = "high" if (impacts or linked) else "low"
    bear_sum = sum(1 for i in impacts if i.get("sentiment") == "bearish")
    bull_sum = sum(1 for i in impacts if i.get("sentiment") == "bullish")
    confidence = "high" if (bear_sum + bull_sum > 0 or linked) else "low"

    enrichment = {
        "version": ENRICH_VERSION,
        "relevance": relevance,
        "importance": _importance(item, bear_sum, bull_sum),
        "confidence": confidence,
        "impacts": impacts[:8],
        "chain": chain[:6],
        "linked_codes": linked,
        "enriched_by": "rules",
        "enriched_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    return {**item, "enrichment": enrichment}


def enrich_items_batch(
    items: Sequence[Dict[str, Any]],
    *,
    force: bool = False,
) -> List[Dict[str, Any]]:
    """批量规则 enrich；已有且 version 匹配则跳过（除非 force）。"""
    out: List[Dict[str, Any]] = []
    for raw in items:
        if not isinstance(raw, dict):
            continue
        en = raw.get("enrichment") if isinstance(raw.get("enrichment"), dict) else {}
        if (
            not force
            and en.get("version") == ENRICH_VERSION
            and en.get("enriched_by") in ("rules", "llm")
        ):
            out.append(raw)
            continue
        out.append(enrich_news_item(raw))
    return out


def enrich_items_with_llm_fallback(
    items: Sequence[Dict[str, Any]],
    *,
    max_llm_items: int = 12,
    config: Any = None,
) -> List[Dict[str, Any]]:
    """规则 enrich 后，对 confidence=low 且 relevance=high 的条目尝试 LLM。"""
    from src.config import get_config

    cfg = config or get_config()
    enriched = enrich_items_batch(items)
    if not getattr(cfg, "ths_news_llm_enrich_enabled", False):
        return enriched

    pending: List[Dict[str, Any]] = []
    for it in enriched:
        en = it.get("enrichment") or {}
        if en.get("confidence") == "low" and en.get("relevance") == "high":
            pending.append(it)
        if len(pending) >= max(1, max_llm_items):
            break

    if not pending:
        return enriched

    try:
        from src.services.ths_news_enrich_llm import llm_enrich_news_batch

        patched = llm_enrich_news_batch(pending, config=cfg)
        by_seq = {str(it.get("seq") or it.get("id") or ""): it for it in patched}
        result: List[Dict[str, Any]] = []
        for it in enriched:
            key = str(it.get("seq") or it.get("id") or "")
            result.append(by_seq.get(key) or it)
        return result
    except Exception as exc:
        logger.warning("[THSNewsEnrich] LLM fallback skipped: %s", exc)
        return enriched


def item_sector_sentiment(item: Dict[str, Any], sector: str) -> Optional[str]:
    """取某板块对该条新闻的多空（优先 enrichment.impacts）。"""
    en = item.get("enrichment") if isinstance(item.get("enrichment"), dict) else {}
    for imp in en.get("impacts") or []:
        if not isinstance(imp, dict):
            continue
        if str(imp.get("sector") or "") == sector:
            return str(imp.get("sentiment") or "neutral")
    blob = _blob(item)
    if sector and any(k in blob for k in expand_sector_keywords(sector)):
        sent, _, _ = _score_sentiment(blob, sector)
        return sent
    return None


def expand_sector_keywords(sector: str) -> Tuple[str, ...]:
    for name, kws in _SECTOR_LEXICON:
        if name == sector or sector in name or name in sector:
            return kws
    return (sector,)


def collect_linked_codes(items: Sequence[Dict[str, Any]]) -> List[Dict[str, str]]:
    """汇总 linked_codes，去重。"""
    seen: set[str] = set()
    out: List[Dict[str, str]] = []
    for it in items:
        en = it.get("enrichment") if isinstance(it.get("enrichment"), dict) else {}
        for row in en.get("linked_codes") or it.get("stocks") or []:
            if isinstance(row, dict):
                code = str(row.get("code") or "").strip().zfill(6)[-6:]
                if len(code) == 6 and code not in seen:
                    seen.add(code)
                    out.append(
                        {
                            "code": code,
                            "name": str(row.get("name") or "").strip(),
                            "link": str(row.get("link") or "direct"),
                        }
                    )
    return out
