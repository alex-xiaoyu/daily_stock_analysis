# -*- coding: utf-8 -*-
"""小助手实战产出：归档大盘分析 + 次日推荐，供胜率回测与问题复盘。"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

_REPO = Path(__file__).resolve().parents[2]
_REPORTS = _REPO / "reports"
_DATA_DIR = _REPO / "data" / "short_term_assistant"

_RE_BAR_DATE = re.compile(r"行情基准日[：:]\s*(\d{4}-\d{2}-\d{2})")
_RE_RECO_TICKET = re.compile(
    r"(?:[-\s*]*)(?:\*{1,2})?\s*推荐票\s*\d+\s*(?:\*{1,2})?\s*[：:]\s*(?:\*{1,2})?\s*(\d{6})\s*(?:\*{1,2})?\s*([^\n（(*]+)?",
    re.I,
)
_RE_SECTION_MARKET = re.compile(
    r"(###?\s*一[、.]?\s*[^\n]+|##\s*一[、.]?\s*[^\n]+)",
    re.I,
)
_RE_SECTION_RECO = re.compile(
    r"(?:^|\n)\s*(?:#{1,3}\s*)?三[、.]?\s*次日(?:实战)?推荐",
    re.I | re.M,
)
# 模型常输出 **一、…** 而非 ## 标题
_RE_BOLD_LAYER_HEADING = re.compile(
    r"^(\s*)\*{1,2}\s*(第?[一二三四五六七八]、[^\*\n]+?)\s*\*{1,2}\s*$",
    re.M,
)
_RE_MARKET_REVIEW_DATE_TITLE = re.compile(
    r"\*\*极致复盘（\d{4}[‑-]\d{2}[‑-]\d{2}）\*\*"
)


def normalize_market_analysis_markdown(text: str) -> str:
    """将 **一、…** 等转为标准 ## Markdown 标题，便于 reports 阅读与 diff。"""
    body = (text or "").strip()
    if not body:
        return ""

    def _to_h2(m: re.Match[str]) -> str:
        indent = m.group(1) or ""
        title = (m.group(2) or "").strip()
        if title.startswith("#"):
            return m.group(0)
        return f"{indent}## {title}"

    body = _RE_BOLD_LAYER_HEADING.sub(_to_h2, body)
    # 行尾多余空格（部分模型输出）影响部分 Markdown 解析
    body = "\n".join(line.rstrip() for line in body.splitlines())
    return body.strip()


def normalize_market_review_title_date(text: str, bar_date: str) -> str:
    """将正文中的「极致复盘（YYYY-MM-DD）」统一到归档 bar_date。"""
    body = (text or "").strip()
    bd = str(bar_date or "").strip()[:10]
    if not body or not bd:
        return body
    normalized_bd = bd.replace("-", "‑")
    return _RE_MARKET_REVIEW_DATE_TITLE.sub(
        f"**极致复盘（{normalized_bd}）**",
        body,
    )


def extract_market_analysis_body(content: str) -> str:
    """提取大盘分析段（「三、次日实战推荐」之前；无推荐段则取全文）。"""
    from src.services.short_term_assistant_validate import strip_assistant_qc_footer

    cleaned = strip_assistant_qc_footer(content)
    market_part, _ = split_practice_sections(cleaned)
    return normalize_market_analysis_markdown(market_part or cleaned)


def should_archive_assistant_market(message: str, content: str) -> bool:
    """是否值得单独归档大盘分析 Markdown。"""
    body = (content or "").strip()
    if len(body) < 280:
        return False
    if body.startswith("⚠️"):
        return False
    msg = (message or "").strip()
    market_markers = (
        "资金轮动与跷跷板",
        "一、客观数据",
        "## 一、",
        "### 一、",
        "**一、",
        "第二层",
        "指数全景",
    )
    if not any(m in body for m in market_markers):
        return False
    if "三、次日实战推荐" in body and "资金轮动与跷跷板" not in body:
        return False
    if any(k in msg for k in ("大盘", "复盘", "分析", "推荐", "实战", "次日", "盘面", "极致")):
        return True
    return False


def _market_md_filename(bar_date: str) -> Path:
    compact = bar_date.replace("-", "")
    return _REPORTS / f"assistant_market_{compact}.md"


def _market_json_path(bar_date: str) -> Path:
    return _DATA_DIR / f"market_{bar_date}.json"


_ARCHIVE_READY_MARKERS = (
    "资金轮动",
    "一、客观",
    "## 一、",
    "### 一、",
    "客观数据",
)


def _read_market_md_body(path: Path) -> str:
    """读取 assistant_market_*.md 正文（跳过 YAML 式头与首个 ---）。"""
    text = path.read_text(encoding="utf-8")
    parts = text.split("\n---\n", 1)
    if len(parts) >= 2:
        return parts[1].strip()
    return extract_market_analysis_body(text)


def load_assistant_market_archive(bar_date: str) -> Optional[Dict[str, Any]]:
    """加载 bar_date 对应极致复盘归档（reports md 为正文真源，JSON 仅补元数据）。"""
    bd = (bar_date or "").strip()
    if not bd:
        return None

    mp = _market_md_filename(bd)
    md_body = ""
    report_md_rel = ""
    if mp.is_file():
        md_body = _read_market_md_body(mp).strip()
        try:
            report_md_rel = str(mp.relative_to(_REPO))
        except ValueError:
            report_md_rel = mp.name

    json_data: Optional[Dict[str, Any]] = None
    jp = _market_json_path(bd)
    if jp.is_file():
        try:
            data = json.loads(jp.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                json_data = data
        except json.JSONDecodeError:
            logger.warning("[AssistantMarket] 归档 JSON 解析失败: %s", jp.name)

    if md_body:
        payload: Dict[str, Any] = {
            "bar_date": bd,
            "market_analysis": md_body,
            "report_md": report_md_rel or (json_data or {}).get("report_md") or "",
            "source": "assistant_market_md",
        }
        if json_data:
            for key in (
                "saved_at",
                "session_id",
                "emotion_phase",
                "participation_mode",
                "market_facts_bar_date",
                "validation",
            ):
                if json_data.get(key) is not None:
                    payload[key] = json_data[key]
        return payload

    if json_data:
        return json_data

    return None


def get_assistant_market_body_for_practice(
    bar_date: str,
    *,
    max_chars: int = 12000,
) -> Optional[str]:
    """次日推荐 lite 注入用：归档大盘段（可截断）。"""
    archive = load_assistant_market_archive(bar_date)
    if not archive:
        return None
    body = (archive.get("market_analysis") or "").strip()
    if not body:
        full = (archive.get("full_content") or "").strip()
        body = extract_market_analysis_body(full) if full else ""
    if not body:
        mp = _market_md_filename(bar_date)
        if mp.is_file():
            body = _read_market_md_body(mp)
    body = normalize_market_analysis_markdown(body.strip())
    if not body:
        return None
    if max_chars > 0 and len(body) > max_chars:
        body = (
            body[:max_chars].rstrip()
            + "\n\n…（归档已截断，完整见 reports/assistant_market_*.md）"
        )
    return body


def is_assistant_market_archive_ready(bar_date: str) -> bool:
    """是否存在可用于次日推荐 lite 的极致复盘归档。"""
    body = get_assistant_market_body_for_practice(bar_date, max_chars=0)
    if not body or len(body) < 400:
        return False
    return any(m in body for m in _ARCHIVE_READY_MARKERS)


def get_assistant_market_digest_for_practice(
    bar_date: str,
    *,
    max_chars: int = 4500,
) -> Optional[str]:
    """次日推荐 lite：只注入第二节资金轮动 + 第七节总结，避免整份八节。"""
    body = get_assistant_market_body_for_practice(bar_date, max_chars=0)
    if not body:
        return None
    parts: List[str] = []
    m2 = re.search(
        r"(?:###?\s*二[、.]?[^\n]*[\s\S]*?)(?=###?\s*三[、.]?|##\s*三[、.]?|\Z)",
        body,
        re.I,
    )
    if m2:
        parts.append(m2.group(0).strip())
    elif "资金轮动" in body:
        idx = body.find("资金轮动")
        parts.append(body[max(0, idx - 120) : idx + 2800].strip())
    m7 = re.search(
        r"(?:###?\s*七[、.]?[^\n]*总结[\s\S]*?)(?=###?\s*八[、.]?|##\s*八[、.]?|\Z)",
        body,
        re.I,
    )
    if m7:
        parts.append(m7.group(0).strip()[:900])
    digest = "\n\n---\n\n".join(p for p in parts if p)
    if not digest:
        digest = body[:max_chars]
    elif max_chars > 0 and len(digest) > max_chars:
        digest = (
            digest[:max_chars].rstrip()
            + "\n\n…（完整极致复盘见 reports/assistant_market_*.md）"
        )
    return digest or None


def _slim_emotion_for_picker(emotion: Any) -> Any:
    if not isinstance(emotion, dict):
        return emotion
    return {
        k: emotion.get(k)
        for k in (
            "phase",
            "phase_label",
            "sub_phase",
            "participation_mode",
            "position_advice",
            "tomorrow_hint",
        )
        if emotion.get(k) is not None
    }


def build_picker_name_map(picker: Dict[str, Any]) -> Dict[str, str]:
    """从候选池 leaders / board_ladder 构建 code→名称。"""
    out: Dict[str, str] = {}
    for key in ("limit_pool_leaders", "board_ladder", "trend_candidates"):
        for row in picker.get(key) or []:
            if not isinstance(row, dict):
                continue
            code = str(row.get("code") or "").strip().zfill(6)[-6:]
            name = str(row.get("name") or "").strip()
            if re.fullmatch(r"\d{6}", code) and name:
                out[code] = name
    return out


def build_non_limit_trend_candidates(
    snapshot: Dict[str, Any],
    *,
    max_items: int = 36,
) -> List[Dict[str, Any]]:
    """构建非涨停趋势候选池：优先人气股中未涨停票，按行业聚类。"""
    bar_date = str(
        (snapshot.get("market_facts") or {}).get("bar_date")
        or snapshot.get("effective_trading_date")
        or snapshot.get("market_bar_date")
        or ""
    ).strip()[:10]
    if not bar_date:
        return []
    try:
        from src.services.practice_reco_structure import build_limit_pool_ticket_map
        from src.services.short_term_market_cache import load_market_snapshot
    except Exception:
        return []

    cached = load_market_snapshot(bar_date) or {}
    hot_rows = list(cached.get("hot_stocks") or [])
    if not hot_rows:
        return []
    pool_map = build_limit_pool_ticket_map(snapshot)
    industry_map: Dict[str, str] = {}
    for row in cached.get("limit_up_pool") or []:
        if not isinstance(row, dict):
            continue
        code = str(row.get("code") or "").strip().zfill(6)[-6:]
        ind = str(row.get("industry") or "").strip()
        if code.isdigit() and ind:
            industry_map[code] = ind

    out: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for row in hot_rows:
        if not isinstance(row, dict):
            continue
        raw_code = str(row.get("code") or "").strip()
        code = raw_code[-6:] if len(raw_code) >= 6 else raw_code.zfill(6)
        if not code.isdigit() or code in seen:
            continue
        cp = row.get("change_pct")
        try:
            cp_val = float(cp)
        except (TypeError, ValueError):
            continue
        # 非打板主池：过滤当日涨停与跌停极端票，保留趋势/首板前后结构。
        if cp_val >= 9.7 or cp_val <= -9.0:
            continue
        if code in pool_map:
            continue
        seen.add(code)
        out.append(
            {
                "code": code,
                "name": str(row.get("name") or "").strip(),
                "change_pct": round(cp_val, 2),
                "rank": row.get("rank"),
                "industry": industry_map.get(code, "未知"),
                "source": str(row.get("source") or "").strip(),
                "selection_hint": "非涨停趋势候选（优先）",
            }
        )
        if len(out) >= max_items:
            break
    return out


def build_sector_pairs_for_picker(
    picker: Dict[str, Any],
    *,
    snapshot: Optional[Dict[str, Any]] = None,
    max_pairs: int = 10,
) -> List[Dict[str, Any]]:
    """同板块成对候选：优先非涨停趋势池，其次涨停池（供模型按对选股）。"""
    from collections import defaultdict

    from src.services.practice_reco_structure import build_ref_price_map

    rows: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for key in ("trend_candidates", "limit_pool_leaders", "board_ladder"):
        for row in picker.get(key) or []:
            if not isinstance(row, dict):
                continue
            code = str(row.get("code") or "").strip().zfill(6)[-6:]
            if not re.fullmatch(r"\d{6}", code) or code in seen:
                continue
            seen.add(code)
            rows.append(
                {
                    "code": code,
                    "name": str(row.get("name") or "").strip(),
                    "industry": str(row.get("industry") or "").strip(),
                    "boards": row.get("boards") or row.get("consecutive_boards"),
                    "is_non_limit_trend": bool(row.get("is_non_limit_trend")),
                }
            )

    ref_prices = build_ref_price_map(snapshot or {})
    industry_from_cache: Dict[str, str] = {}
    bar_date = str(picker.get("bar_date") or "").strip()[:10]
    if bar_date:
        try:
            from src.services.short_term_market_cache import load_market_snapshot

            cached = load_market_snapshot(bar_date)
            if cached:
                for row in cached.get("limit_up_pool") or []:
                    if not isinstance(row, dict):
                        continue
                    code = str(row.get("code") or "").strip().zfill(6)[-6:]
                    ind = str(row.get("industry") or "").strip()
                    if code.isdigit() and ind:
                        industry_from_cache[code] = ind
        except Exception:
            pass

    pool_extra: Dict[str, Dict[str, Any]] = {}
    if bar_date:
        try:
            from src.services.practice_reco_structure import build_limit_pool_ticket_map

            pool_extra = build_limit_pool_ticket_map(snapshot or {"market_facts": {"bar_date": bar_date}})
        except Exception:
            pool_extra = {}

    groups: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for row in rows:
        ind = row.get("industry") or industry_from_cache.get(row["code"]) or "未知"
        code = row["code"]
        merged = {**row, "industry": ind}
        extra = pool_extra.get(code) or {}
        if extra.get("change_pct") is not None:
            merged["change_pct"] = extra.get("change_pct")
        if extra.get("boards") is not None:
            merged["boards"] = extra.get("boards")
        if extra.get("turnover_rate") is not None:
            merged["turnover_rate"] = extra.get("turnover_rate")
        if ref_prices.get(code) is not None:
            merged["ref_price"] = ref_prices[code]
        groups[ind].append(merged)

    def _rank_key(stock: Dict[str, Any]) -> Tuple[int, float, float]:
        boards = int(stock.get("boards") or 0)
        try:
            cp = float(stock.get("change_pct") or 0)
        except (TypeError, ValueError):
            cp = 0.0
        non_limit_first = 0 if stock.get("is_non_limit_trend") else 1
        return (non_limit_first, -boards, -cp)

    pairs: List[Dict[str, Any]] = []
    for industry, stocks in sorted(groups.items(), key=lambda x: -len(x[1])):
        if len(stocks) < 2:
            continue
        ranked = sorted(stocks, key=_rank_key)
        leader, runner = ranked[0], ranked[1]
        leader_tag = (
            "非涨停趋势"
            if leader.get("is_non_limit_trend")
            else f"{leader.get('boards') or 0}板"
        )
        pairs.append(
            {
                "industry": industry,
                "recommended_pair": [leader, runner],
                "ranked": ranked[:4],
                "pick_hint": (
                    f"优先 {leader.get('code')}（{leader_tag}）+ "
                    f"{runner.get('code')}；尽量用非涨停趋势票，勿全方向接力"
                ),
                "codes": [leader, runner],
            }
        )
        if len(pairs) >= max_pairs:
            break
    return pairs


def build_post_bar_news_overlay(
    bar_date: str,
    *,
    limit: int = 25,
    refresh: bool = False,
    sectors: Optional[List[str]] = None,
    snapshot: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """bar_date 收盘后 / 近 48h 快讯 enrich + 板块链路（休市 overlay）。"""
    if refresh:
        try:
            from src.services.stock_news_fallback import maybe_refresh_ths_realtime_news

            maybe_refresh_ths_realtime_news()
        except Exception as exc:
            logger.debug("[AssistantPractice] THS news refresh skipped: %s", exc)

    from src.config import get_config
    from src.services.ths_realtime_news_store import get_headlines_for_practice

    cfg = get_config()
    analysis_enabled = bool(getattr(cfg, "post_bar_news_analysis_enabled", True))
    lookback_hours = int(getattr(cfg, "ths_news_lookback_hours", 48))
    llm_fb = bool(getattr(cfg, "ths_news_llm_enrich_enabled", False))

    if analysis_enabled:
        items = get_headlines_for_practice(
            bar_date,
            max_age_hours=lookback_hours,
            enrich=True,
            llm_fallback=llm_fb,
        )
    else:
        from src.services.ths_realtime_news_store import get_headlines_since_bar_close

        items = get_headlines_since_bar_close(bar_date, limit=limit)

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    overlay: Dict[str, Any] = {
        "bar_date": bar_date,
        "as_of": now_str,
        "count": len(items),
        "total_fetched": len(items),
        "items": items,
        "analysis_enabled": analysis_enabled,
        "lookback_hours": lookback_hours,
    }

    if analysis_enabled:
        from src.services.post_bar_news_analysis import (
            analyze_post_bar_news,
            extract_sectors_from_market_text,
        )

        sector_names = list(sectors or [])
        if not sector_names:
            digest = get_assistant_market_digest_for_practice(bar_date) or ""
            body = get_assistant_market_body_for_practice(bar_date, max_chars=0) or ""
            sector_names = extract_sectors_from_market_text(f"{digest}\n{body}")

        pool_codes: List[str] = []
        if snapshot:
            picker = build_practice_picker_context(snapshot, None)
            pool_codes = list((picker.get("name_map") or {}).keys())

        overlay["sectors"] = sector_names
        overlay["analysis"] = analyze_post_bar_news(
            items,
            sector_names,
            limit_pool_codes=pool_codes,
            sector_top5=(
                (snapshot.get("market_facts") or {}).get("sector_top5")
                if isinstance(snapshot, dict)
                else None
            ),
        )

    return overlay


def format_post_bar_news_for_prompt(overlay: Optional[Dict[str, Any]]) -> str:
    """格式化为 staged plan / 买点 Prompt 块。"""
    if not overlay:
        return ""

    if overlay.get("analysis_enabled") and isinstance(overlay.get("analysis"), dict):
        from src.services.post_bar_news_analysis import format_analyzed_news_for_prompt

        return format_analyzed_news_for_prompt(overlay, overlay["analysis"])

    if not overlay.get("items"):
        return ""

    bar = str(overlay.get("bar_date") or "").strip()
    as_of = str(overlay.get("as_of") or "").strip()
    lines = [
        f"【休市期间消息面】行情基准日 {bar} 收盘后至 {as_of}（同花顺快讯，供逻辑引用，勿编造）：",
        "",
    ]
    for i, item in enumerate(overlay.get("items") or [], start=1):
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        pub = str(item.get("published_at") or "").strip()
        digest = str(item.get("digest") or "").strip()
        if not title:
            continue
        line = f"{i}. [{pub}] {title}"
        if digest and digest != title:
            line += f" — {digest[:120]}"
        lines.append(line)
        if i >= 20:
            break
    return "\n".join(lines).strip()


def build_practice_picker_context(
    snapshot: Dict[str, Any],
    archive: Optional[Dict[str, Any]] = None,
    *,
    news_overlay: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """次日推荐 lite：仅保留选股相关精简 facts，避免整包 market_facts。"""
    facts = snapshot.get("market_facts") if isinstance(snapshot.get("market_facts"), dict) else {}
    bar_date = str(
        facts.get("bar_date")
        or snapshot.get("market_bar_date")
        or snapshot.get("effective_trading_date")
        or ""
    )
    lps = facts.get("limit_pool_summary") if isinstance(facts.get("limit_pool_summary"), dict) else {}
    leaders = list(lps.get("leaders") or [])[:12]
    ladder_raw = facts.get("board_ladder")
    if isinstance(ladder_raw, list) and ladder_raw and isinstance(ladder_raw[0], dict):
        board_ladder = ladder_raw[:20]
    else:
        board_ladder = leaders
    logic = facts.get("logic_seeds") or []
    if isinstance(logic, list) and len(logic) > 12:
        logic = logic[:12]
    ctx: Dict[str, Any] = {
        "bar_date": bar_date,
        "emotion": _slim_emotion_for_picker(facts.get("emotion")),
        "limit_pool_summary": {
            k: lps.get(k)
            for k in ("count", "max_boards", "broken_rate", "top_industries")
            if isinstance(lps, dict) and lps.get(k) is not None
        },
        "limit_pool_leaders": leaders,
        "board_ladder": board_ladder,
        "logic_seeds": logic,
        "capital_rotation_seeds": facts.get("capital_rotation_seeds"),
        "sector_top5": facts.get("sector_top5"),
        "sector_bottom5": facts.get("sector_bottom5"),
    }
    if archive:
        ctx["assistant_market_archive"] = {
            "bar_date": archive.get("bar_date"),
            "report_md": archive.get("report_md"),
            "saved_at": archive.get("saved_at"),
        }
    analysis = (news_overlay or {}).get("analysis") if isinstance(news_overlay, dict) else None
    if isinstance(analysis, dict):
        ctx["news_hit_codes"] = list(analysis.get("news_hit_codes") or [])[:12]
        ctx["news_avoid_codes"] = list(analysis.get("news_avoid_codes") or [])[:12]
        ctx["news_sector_verdicts"] = [
            {
                "sector": b.get("sector"),
                "verdict": b.get("verdict"),
                "bearish_count": b.get("bearish_count"),
                "bullish_count": b.get("bullish_count"),
            }
            for b in (analysis.get("sector_blocks") or [])
            if isinstance(b, dict)
        ][:10]
    trend_candidates = build_non_limit_trend_candidates(snapshot, max_items=36)
    if trend_candidates:
        ctx["trend_candidates"] = [
            {**row, "is_non_limit_trend": True} for row in trend_candidates
        ]
        ctx["selection_policy"] = {
            "primary_pool": "trend_candidates",
            "non_limit_min_tickets": 4,
            "forbid_all_jieli": True,
            "note": "先板块持续性，再板块内结构，最后买点。",
        }
    ctx["sector_pairs"] = build_sector_pairs_for_picker(ctx, snapshot=snapshot)
    ctx["name_map"] = build_picker_name_map(ctx)
    from src.services.practice_reco_structure import (
        build_limit_pool_ticket_map,
        build_signal_day_stock_dossiers,
    )

    dossiers = build_signal_day_stock_dossiers(snapshot, max_codes=28)
    if dossiers:
        ctx["signal_day_stock_dossiers"] = dossiers

    pool = build_limit_pool_ticket_map(snapshot)
    if pool:
        ctx["signal_day_limit_pool"] = {
            "bar_date": bar_date,
            "execution_hint": "T+1 早盘执行",
            "tickets": [
                {
                    "code": c,
                    "name": v.get("name"),
                    "change_pct": v.get("change_pct"),
                    "boards": v.get("boards"),
                    "industry": v.get("industry"),
                }
                for c, v in sorted(
                    pool.items(),
                    key=lambda x: (-(x[1].get("boards") or 0), -(x[1].get("change_pct") or 0)),
                )[:24]
            ],
        }
    return ctx


def build_market_analysis_markdown(
    *,
    bar_date: str,
    content: str,
    session_id: str,
    saved_at: Optional[str] = None,
) -> str:
    ts = saved_at or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    body = normalize_market_review_title_date(
        extract_market_analysis_body(content),
        bar_date,
    )
    lines = [
        f"# 小助手大盘分析（{bar_date}）",
        "",
        f"> 生成：{ts}  |  session：`{session_id}`  |  行情基准日：{bar_date}",
        f"> 来源：Web 短线小助手 · 五层资金因果分析",
        "",
        "---",
        "",
        body,
        "",
    ]
    return "\n".join(lines).strip() + "\n"


def resolve_assistant_market_archive_bar_date(
    snapshot: Optional[Dict[str, Any]] = None,
    *,
    bar_date: Optional[str] = None,
) -> str:
    """归档键：显式 ``bar_date`` > 有效交易日；不用 stale 的 ``market_bar_date``。"""
    if bar_date and str(bar_date).strip():
        return str(bar_date).strip()[:10]
    snap = snapshot or {}
    effective = str(snap.get("effective_trading_date") or "").strip()[:10]
    if effective:
        stale = str(snap.get("market_bar_date") or "").strip()[:10]
        if stale and stale != effective and snap.get("market_cache_stale"):
            logger.info(
                "[AssistantMarket] 归档用 effective=%s（忽略 stale market_bar_date=%s）",
                effective,
                stale,
            )
        return effective
    from src.core.trading_calendar import get_effective_trading_date

    return get_effective_trading_date("cn").strftime("%Y-%m-%d")


def save_assistant_market_analysis(
    *,
    message: str,
    content: str,
    session_id: str,
    bar_date: Optional[str] = None,
    snapshot: Optional[Dict[str, Any]] = None,
    validation: Optional[Dict[str, Any]] = None,
) -> Optional[Path]:
    """落盘大盘分析：reports/assistant_market_{date}.md + data/short_term_assistant/market_{date}.json"""
    if not should_archive_assistant_market(message, content):
        return None
    if validation and not validation.get("ok"):
        logger.warning(
            "[AssistantMarket] 跳过归档：质检未通过 (%s)",
            "; ".join(str(e) for e in (validation.get("errors") or [])[:3]),
        )
        return None

    snap = snapshot or {}
    bd = resolve_assistant_market_archive_bar_date(snap, bar_date=bar_date)

    saved_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    market_body = normalize_market_review_title_date(
        extract_market_analysis_body(content),
        bd,
    )
    md_path = _market_md_filename(bd)
    md_path.parent.mkdir(parents=True, exist_ok=True)
    md_text = build_market_analysis_markdown(
        bar_date=bd,
        content=content,
        session_id=session_id,
        saved_at=saved_at,
    )
    md_path.write_text(md_text, encoding="utf-8")

    try:
        report_md_rel = str(md_path.relative_to(_REPO))
    except ValueError:
        report_md_rel = md_path.name

    payload: Dict[str, Any] = {
        "bar_date": bd,
        "saved_at": saved_at,
        "session_id": session_id,
        "source": "short_term_assistant_market",
        "user_message_excerpt": (message or "")[:500],
        "market_analysis": market_body,
        "full_content": content,
        "report_md": report_md_rel,
    }
    em = snap.get("market_emotion") or {}
    if em:
        payload["emotion_phase"] = em.get("phase")
        payload["participation_mode"] = em.get("participation_mode")
    mf = snap.get("market_facts") if isinstance(snap.get("market_facts"), dict) else {}
    if mf.get("bar_date"):
        payload["market_facts_bar_date"] = mf.get("bar_date")
    if validation:
        payload["validation"] = validation
    run_diag = snap.get("run_diagnostics")
    if isinstance(run_diag, dict) and run_diag:
        payload["run_diagnostics"] = run_diag

    _DATA_DIR.mkdir(parents=True, exist_ok=True)
    _market_json_path(bd).write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    logger.info(
        "[AssistantMarket] 已归档大盘分析 bar=%s → %s",
        bd,
        md_path.name,
    )
    return md_path


def extract_assistant_reco_codes(text: str, *, max_codes: int = 16) -> List[str]:
    """从「推荐票N：600863 名称」格式提取 A 股代码（去重保序）。"""
    seen: set[str] = set()
    out: List[str] = []
    for m in _RE_RECO_TICKET.finditer(text or ""):
        code = m.group(1)
        if code in seen:
            continue
        seen.add(code)
        out.append(code)
        if max_codes > 0 and len(out) >= max_codes:
            break
    return out


def split_practice_sections(content: str) -> Tuple[str, str]:
    """拆分为 (大盘分析段, 次日推荐段)。"""
    text = (content or "").strip()
    if not text:
        return "", ""
    m = _RE_SECTION_RECO.search(text)
    if not m:
        return text, ""
    return text[: m.start()].strip(), text[m.start() :].strip()


def practice_reco_text_for_validation(
    content: str,
    *,
    practice_append_only: bool = False,
) -> str:
    """质检用推荐段（append 模式先剥离模型误贴八节/merge 前正文）。"""
    from src.services.short_term_assistant_validate import strip_assistant_qc_footer

    text = strip_assistant_qc_footer(content or "").strip()
    if not text:
        return ""
    if practice_append_only:
        reco = extract_recommendation_only(text)
        if reco:
            return reco.strip()
    _, reco = split_practice_sections(text)
    return (reco or text).strip()


def extract_recommendation_only(agent_output: str) -> str:
    """从 Agent 产出中提取推荐段（忽略误写的八节大盘）。"""
    from src.services.short_term_assistant_validate import strip_assistant_qc_footer

    text = strip_assistant_qc_footer(agent_output or "").strip()
    if not text:
        return ""
    _, reco = split_practice_sections(text)
    if reco:
        return reco.strip()
    m_dir = re.search(
        r"(?:^|\n)\s*(?:#{1,3}\s*)?方向\s*[1-9]\d*\s*[：:【]",
        text,
        re.I,
    )
    if m_dir:
        tail = text[m_dir.start() :].strip()
        if not re.search(r"三[、.]?\s*次日", tail[:300], re.I):
            tail = "三、次日实战推荐\n\n" + tail
        return tail
    markers = ("次日实战推荐", "推荐票", "方向1", "方向 1")
    if any(m in text for m in markers):
        # 模型贴了八节又写推荐但未用标准章节标题：尽量从「次日实战推荐」或首个推荐票截取
        m_reco = re.search(r"三[、.]?\s*次日(?:实战)?推荐", text, re.I)
        if m_reco:
            return text[m_reco.start() :].strip()
        m_ticket = re.search(r"推荐票\s*1\s*[：:]", text, re.I)
        if m_ticket:
            head = "三、次日实战推荐\n\n"
            return head + text[m_ticket.start() :].strip()
        return text
    if extract_assistant_reco_codes(text):
        return text
    return ""


def merge_practice_with_market_archive(market_body: str, agent_output: str) -> str:
    """将归档八节与 Agent 推荐段合并为完整实战产出。"""
    market = normalize_market_analysis_markdown((market_body or "").strip())
    reco = extract_recommendation_only(agent_output)
    if market and reco:
        return f"{market.rstrip()}\n\n{reco.strip()}"
    if market:
        return market
    return (agent_output or "").strip()


def should_archive_assistant_practice(message: str, content: str) -> bool:
    """是否值得归档（含次日推荐结构且非空错误提示）。"""
    from src.services.short_term_assistant_validate import strip_assistant_qc_footer

    body = strip_assistant_qc_footer(content).strip()
    if len(body) < 400:
        return False
    if body.startswith("⚠️"):
        return False
    msg = (message or "").strip()
    from src.core.core_analysis_prompt import is_market_review_only_query

    if is_market_review_only_query(msg) and not _RE_SECTION_RECO.search(body):
        return False
    if not ("次日" in msg or "推荐" in msg or "实战" in msg):
        return False
    if not _RE_SECTION_RECO.search(body):
        return False
    if len(extract_assistant_reco_codes(body)) < 2:
        return False
    return True


def _md_filename(bar_date: str) -> Path:
    compact = bar_date.replace("-", "")
    return _REPORTS / f"assistant_practice_{compact}.md"


def _json_path(bar_date: str) -> Path:
    return _DATA_DIR / f"{bar_date}.json"


def build_practice_markdown(
    *,
    bar_date: str,
    content: str,
    session_id: str,
    codes: List[str],
    saved_at: Optional[str] = None,
) -> str:
    ts = saved_at or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    market_part, reco_part = split_practice_sections(content)
    lines = [
        f"# 小助手实战归档（{bar_date}）",
        "",
        f"> 生成：{ts}  |  session：`{session_id}`  |  行情基准日：{bar_date}",
        f"> 用途：胜率回测（`scripts/compare_winrate.py`）与策略问题复盘",
        "",
    ]
    if market_part:
        lines.extend(["---", "", normalize_market_analysis_markdown(market_part), ""])
    if reco_part:
        lines.extend(["---", "", reco_part, ""])
    elif not market_part:
        lines.extend(["---", "", content.strip(), ""])
    if codes:
        lines.extend(
            [
                "---",
                "",
                "## 附录 · 提取推荐代码",
                "",
                ", ".join(codes),
                "",
            ]
        )
    return "\n".join(lines).strip() + "\n"


def save_assistant_practice(
    *,
    message: str,
    content: str,
    session_id: str,
    bar_date: Optional[str] = None,
    snapshot: Optional[Dict[str, Any]] = None,
    validation: Optional[Dict[str, Any]] = None,
) -> Optional[Path]:
    """
    落盘小助手实战产出：reports/assistant_practice_{date}.md + data/short_term_assistant/{date}.json
    """
    if not should_archive_assistant_practice(message, content):
        return None
    if validation and not validation.get("ok"):
        logger.warning(
            "[AssistantPractice] 跳过归档：质检未通过 (%s)",
            "; ".join(str(e) for e in (validation.get("errors") or [])[:3]),
        )
        return None

    snap = snapshot or {}
    bd = resolve_assistant_market_archive_bar_date(snap, bar_date=bar_date)

    codes = extract_assistant_reco_codes(content)
    market_part, reco_part = split_practice_sections(content)
    saved_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    md_path = _md_filename(bd)
    md_path.parent.mkdir(parents=True, exist_ok=True)
    md_text = build_practice_markdown(
        bar_date=bd,
        content=content,
        session_id=session_id,
        codes=codes,
        saved_at=saved_at,
    )
    md_path.write_text(md_text, encoding="utf-8")

    try:
        report_md_rel = str(md_path.relative_to(_REPO))
    except ValueError:
        report_md_rel = md_path.name

    payload: Dict[str, Any] = {
        "bar_date": bd,
        "saved_at": saved_at,
        "session_id": session_id,
        "source": "short_term_assistant",
        "user_message_excerpt": (message or "")[:500],
        "codes": codes,
        "code_count": len(codes),
        "market_analysis": market_part,
        "next_day_recommendations": reco_part,
        "full_content": content,
        "report_md": report_md_rel,
    }
    em = snap.get("market_emotion") or {}
    if em:
        payload["emotion_phase"] = em.get("phase")
        payload["participation_mode"] = em.get("participation_mode")
    if validation:
        payload["validation"] = validation

    _DATA_DIR.mkdir(parents=True, exist_ok=True)
    _json_path(bd).write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    logger.info(
        "[AssistantPractice] 已归档 bar=%s codes=%s → %s",
        bd,
        len(codes),
        md_path.name,
    )
    return md_path


def parse_bar_date_from_practice_md(md_text: str) -> Optional[str]:
    m = _RE_BAR_DATE.search(md_text or "")
    return m.group(1) if m else None


def parse_bar_date_from_practice_filename(path: Path) -> Optional[str]:
    m = re.search(r"assistant_practice_(\d{8})\.md$", path.name)
    if not m:
        return None
    s = m.group(1)
    return f"{s[:4]}-{s[4:6]}-{s[6:8]}"
