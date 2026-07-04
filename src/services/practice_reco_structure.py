# -*- coding: utf-8 -*-
"""次日实战推荐段：方向拆分、板块推断、分票结构校验。"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from src.services.short_term_assistant_practice import _RE_RECO_TICKET
from src.services.ths_news_enrich import _SECTOR_LEXICON, expand_sector_keywords

_RE_DIR_SPLIT = re.compile(
    r"(?=(?:#{1,6}\s*)?方向\s*[1-9]\d*\s*[：:【])",
    re.I | re.M,
)
_RE_DIRECTION_TITLE = re.compile(
    r"(?:#{1,6}\s*)?方向\s*[1-9]\d*\s*[：:【]([^\n]+)",
    re.I,
)
_RE_TICKET_HEAD = re.compile(
    r"(?:\*{0,2})?\s*推荐票\s*(\d+)\s*(?:\*{0,2})?\s*[：:]",
    re.I,
)
# 表格行：推荐票1 | 000539 | 粤电力A | 理由…
_RE_TICKET_TABLE = re.compile(
    r"推荐票\s*(\d+)\s*(?:\||\t|｜)\s*(\d{6})\s*(?:\||\t|｜)\s*([^\|\t\n｜]+)"
    r"(?:\s*(?:\||\t|｜)\s*([^\n]+))?",
    re.I,
)
_RE_SHARED_BUY_BLOCK = re.compile(
    r"(?:^|\n)\s*买点\s*(?:[：:])?\s*\n+([\s\S]*?)"
    r"(?=\n\s*止损\s*/\s*止盈|\n\s*(?:建议仓位|风险提示|操作纪律|依据说明)|$)",
    re.I,
)
_RE_SHARED_STOP_BLOCK = re.compile(
    r"(?:^|\n)\s*止损\s*/\s*止盈\s*(?:[：:])?\s*\n+([\s\S]*)",
    re.I,
)
_RE_NEXT_SECTION = re.compile(
    r"\n\s*(?:建议仓位|风险提示|操作纪律|依据说明|"
    r"#{1,3}\s*方向\s*[2-9]|方向\s*[2-9]\s*[：:【])",
    re.I,
)
_RE_SLOT_OPS_LINE = re.compile(
    r"票\s*(\d+)\s*(?:[（(][^）)\n]+[）)])?\s*[：:]\s*([^\n]+)",
    re.I,
)
_UNICODE_DASH = re.compile(r"[\u2010-\u2015\u2212\uFE58\uFE63\uFF0D]")
_RE_CROSS_SECTOR_FILLER = re.compile(
    r"联动|配套|提供支撑|板块联动|同板块能源|防御标的",
    re.I,
)
_RE_PLAY_TYPE = re.compile(r"【\s*(低吸|趋势|接力|潜伏)\s*】", re.I)
_RE_DECLINE_NARRATIVE = re.compile(
    r"跌幅\s*[\d.]+%|大跌|收跌|下跌\s*[\d.]+%|跌了|大幅回落|低位分歧.*跌",
    re.I,
)
_RE_LIMIT_UP_FACT = re.compile(r"涨停|连板|封板|炸板|一字", re.I)
_RE_TIME = re.compile(
    r"(?:0?9|1[0-4])\s*[：:]\s*\d{2}\s*[-~～至]\s*(?:0?9|1[0-4])\s*[：:]\d{2}|"
    r"(?:09|10|11|13|14)\s*[：:]\d{2}",
    re.I,
)
_RE_VOL = re.compile(r"量比\s*[≥≤><=]+\s*[\d.]+|[\d.]+\s*且\s*≤\s*[\d.]+", re.I)
_RE_PRICE = re.compile(
    r"(?:价格|≥|≤|<=|>=|回踩|突破|目标|止损|止盈|元)[^\n]{0,40}?"
    r"(\d+(?:\.\d+)?)\s*元?",
    re.I,
)
_RE_STOP_TP = re.compile(r"止损|止盈", re.I)
_RE_REASON = re.compile(r"理由|具体理由", re.I)
_RE_T_DAY_FACT = re.compile(r"T\s*日\s*走势", re.I)
_RE_PEER_CONTRAST = re.compile(
    r"同板块|龙头|跟风|补涨|较弱|更强|首选|次选|不如|相对|对比|另一|备选",
    re.I,
)
_RE_BOARD_MENTION = re.compile(
    r"(\d+)\s*连板|连板\s*(\d+)|首板|(\d+)\s*板|涨停",
    re.I,
)


def normalize_reco_parser_text(text: str) -> str:
    """统一连字符/空白，便于买点时间窗解析。"""
    return _UNICODE_DASH.sub("-", text or "")


def split_reco_direction_blocks(reco_text: str) -> List[str]:
    """按「方向N」切分推荐段。"""
    text = (reco_text or "").strip()
    if not text:
        return []
    parts = _RE_DIR_SPLIT.split(text)
    blocks = [p.strip() for p in parts if re.search(r"方向\s*[1-9]", p, re.I)]
    return blocks


def extract_direction_title(block: str) -> str:
    m = _RE_DIRECTION_TITLE.search(block or "")
    return (m.group(1) if m else "").strip()


def infer_sectors_from_text(text: str) -> Set[str]:
    blob = (text or "").strip()
    if not blob:
        return set()
    matched: Set[str] = set()
    for sector, kws in _SECTOR_LEXICON:
        if any(k in blob for k in kws):
            matched.add(sector)
        if sector in blob:
            matched.add(sector)
    return matched


def infer_stock_sectors(
    code: str,
    name: str,
    *,
    industry: str = "",
) -> Set[str]:
    blob = f"{name} {industry}".strip()
    sectors = infer_sectors_from_text(blob)
    if not sectors and industry:
        sectors = infer_sectors_from_text(industry)
    return sectors


def sectors_overlap(a: Set[str], b: Set[str]) -> bool:
    if not a or not b:
        return False
    if a & b:
        return True
    for sa in a:
        for sb in b:
            if sa in sb or sb in sa:
                return True
            ka = set(expand_sector_keywords(sa))
            kb = set(expand_sector_keywords(sb))
            if ka & kb:
                return True
    return False


def direction_theme_sectors(title: str) -> Set[str]:
    """从方向标题提取主题板块。"""
    t = (title or "").strip()
    if not t:
        return set()
    m = re.search(r"【[^】]+】([^（(\n—\-]+)", t)
    theme = (m.group(1) if m else t).strip()
    theme = re.split(r"[—\-–]", theme)[0].strip()
    return infer_sectors_from_text(theme)


def _collect_ticket_head_spans(text: str) -> List[Tuple[int, str, str, str]]:
    """返回 [(start, slot, code, name), ...] 按出现顺序。"""
    spans: List[Tuple[int, str, str, str]] = []
    seen_at: Set[int] = set()

    for m in _RE_TICKET_HEAD.finditer(text):
        chunk = text[m.start() : m.start() + 240]
        tm = _RE_RECO_TICKET.search(chunk)
        if not tm:
            continue
        pos = m.start()
        if pos in seen_at:
            continue
        seen_at.add(pos)
        spans.append((pos, m.group(1), tm.group(1), (tm.group(2) or "").strip()))

    for m in _RE_TICKET_TABLE.finditer(text):
        pos = m.start()
        if pos in seen_at:
            continue
        seen_at.add(pos)
        spans.append((pos, m.group(1), m.group(2), (m.group(3) or "").strip()))

    spans.sort(key=lambda x: x[0])
    return spans


def _parse_slot_ops_map(body: str) -> Dict[int, str]:
    """解析「票1（名）：…」「票1：…」行。"""
    out: Dict[int, str] = {}
    for m in _RE_SLOT_OPS_LINE.finditer(body or ""):
        try:
            slot = int(m.group(1))
        except (TypeError, ValueError):
            continue
        line = (m.group(2) or "").strip()
        if not line:
            continue
        if slot in out:
            out[slot] += "\n" + line
        else:
            out[slot] = line
    return out


def _extract_shared_buy_map(block: str) -> Dict[int, str]:
    m = _RE_SHARED_BUY_BLOCK.search(block or "")
    if not m:
        return {}
    return _parse_slot_ops_map(m.group(1))


def _extract_shared_stop_map(block: str) -> Dict[int, str]:
    m = _RE_SHARED_STOP_BLOCK.search(block or "")
    if not m:
        return {}
    body = m.group(1)
    cut = _RE_NEXT_SECTION.split(body, maxsplit=1)
    return _parse_slot_ops_map(cut[0] if cut else body)


def _table_row_reason(segment: str) -> str:
    tm = _RE_TICKET_TABLE.search(segment or "")
    if not tm:
        return ""
    return (tm.group(4) or "").strip()


def _enrich_segments_with_shared_ops(
    block: str, rows: List[Dict[str, str]]
) -> List[Dict[str, str]]:
    """将方向级「买点」「止损/止盈」中的票1/票2 行并入对应分票段。"""
    buy_map = _extract_shared_buy_map(block)
    stop_map = _extract_shared_stop_map(block)
    if not buy_map and not stop_map:
        return rows

    enriched: List[Dict[str, str]] = []
    for row in rows:
        seg = row["segment"]
        try:
            slot = int(row.get("slot") or "0")
        except (TypeError, ValueError):
            slot = 0
        parts = [seg]
        reason_tail = _table_row_reason(seg)
        if reason_tail and not _RE_REASON.search(seg):
            parts.append(f"理由：{reason_tail}")
        if slot and buy_map.get(slot):
            parts.append(f"买点：{buy_map[slot]}")
        if slot and stop_map.get(slot):
            parts.append(f"止损/止盈：{stop_map[slot]}")
        enriched.append({**row, "segment": "\n".join(parts)})
    return enriched


def extract_ticket_segments(block: str) -> List[Dict[str, str]]:
    """方向块内按推荐票1/2（冒号或表格）切分子段，并合并方向级买点/止损。"""
    text = block or ""
    spans = _collect_ticket_head_spans(text)
    if not spans:
        return []
    out: List[Dict[str, str]] = []
    for i, (start, slot, code, name) in enumerate(spans):
        end = spans[i + 1][0] if i + 1 < len(spans) else len(text)
        out.append(
            {
                "slot": slot,
                "code": code,
                "name": name,
                "segment": text[start:end],
            }
        )
    return _enrich_segments_with_shared_ops(text, out)


def extract_all_reco_tickets_from_text(text: str) -> List[Tuple[str, str]]:
    """提取全部推荐票（冒号 + 表格），去重保序。"""
    out: List[Tuple[str, str]] = []
    seen: Set[str] = set()
    for block in split_reco_direction_blocks(text):
        for row in extract_ticket_segments(block):
            code = row["code"]
            if code in seen:
                continue
            seen.add(code)
            out.append((code, row["name"]))
    if out:
        return out
    for m in _RE_RECO_TICKET.finditer(text or ""):
        code = m.group(1)
        if code in seen:
            continue
        seen.add(code)
        out.append((code, (m.group(2) or "").strip()))
    for m in _RE_TICKET_TABLE.finditer(text or ""):
        code = m.group(2)
        if code in seen:
            continue
        seen.add(code)
        out.append((code, (m.group(3) or "").strip()))
    return out


def _segment_has_buy_executable(seg: str) -> bool:
    """时间窗 + 量比 + 价格阈值（含方向级票N 行并入后的段）。"""
    norm = normalize_reco_parser_text(seg or "")
    buy_chunk = ""
    m_buy = re.search(
        r"买点[：:]([^\n]+(?:\n(?![-#\s]*推荐票)[^\n]+)*)",
        norm,
        re.I,
    )
    if m_buy:
        buy_chunk = m_buy.group(1)
    chunks = [buy_chunk] if buy_chunk else []
    for m in _RE_SLOT_OPS_LINE.finditer(norm):
        line = (m.group(2) or "").strip()
        if _RE_TIME.search(line) or "价格" in line or re.search(r"[≥≤><=]\s*[\d.]+", line):
            chunks.append(line)

    def _chunk_ok(chunk: str) -> bool:
        if not chunk:
            return False
        has_time = bool(_RE_TIME.search(chunk))
        has_vol = bool(_RE_VOL.search(chunk))
        has_price = bool(
            re.search(r"(?:价格|≥|≤|>=|<=)\s*[\d.]+", chunk, re.I)
            or re.search(r"[≥≤><=]+\s*[\d.]+\s*元", chunk, re.I)
        )
        return has_time and has_vol and has_price

    if any(_chunk_ok(c) for c in chunks):
        return True
    return bool(_RE_TIME.search(norm)) and bool(_RE_VOL.search(norm)) and bool(
        re.search(r"(?:价格|≥|≤|>=|<=)\s*[\d.]+", norm, re.I)
    )


def ticket_segment_has_executable(segment: str, code: str) -> bool:
    seg = normalize_reco_parser_text(segment or "")
    if code not in seg:
        return False
    has_reason = bool(_RE_REASON.search(seg)) or bool(
        re.search(rf"{re.escape(code)}[^\n]{{0,120}}[（(][^）)]{{6,}}", seg)
    )
    if not has_reason and len(_table_row_reason(seg)) >= 6:
        has_reason = True
    has_buy = _segment_has_buy_executable(seg)
    has_risk = bool(_RE_STOP_TP.search(seg))
    return has_reason and has_buy and has_risk


def count_per_ticket_executable_blocks(reco_text: str) -> int:
    n = 0
    for block in split_reco_direction_blocks(reco_text):
        for row in extract_ticket_segments(block):
            if ticket_segment_has_executable(row["segment"], row["code"]):
                n += 1
    return n


def extract_primary_buy_price_from_segment(segment: str) -> Optional[float]:
    """仅取「买点」行上第一处价格阈值（用于价差质检）。"""
    seg = normalize_reco_parser_text(segment or "")
    m = re.search(r"买点[：:]([^\n]+)", seg, re.I)
    if not m:
        return None
    line = m.group(1)
    m2 = re.search(r"价格\s*[≥≤><=]+\s*(\d+(?:\.\d+)?)", line, re.I)
    if m2:
        try:
            return float(m2.group(1))
        except (TypeError, ValueError):
            return None
    m2 = re.search(r"[≥≤><=]+\s*(\d+(?:\.\d+)?)\s*元", line, re.I)
    if m2:
        try:
            return float(m2.group(1))
        except (TypeError, ValueError):
            return None
    return None


def extract_buy_prices_from_segment(segment: str) -> List[float]:
    """仅提取「买点」行/段内的触发价位；忽略量比、时间窗等数字。"""
    primary = extract_primary_buy_price_from_segment(segment)
    if primary is not None:
        return [primary]
    seg = segment or ""
    chunks: List[str] = []
    m = re.search(r"买点[：:]([^\n]+)", seg, re.I)
    if m:
        chunks.append(m.group(1))
    for sm in _RE_SLOT_OPS_LINE.finditer(seg):
        line = (sm.group(2) or "").strip()
        if re.search(r"(?:价格|≥|≤|>=|<=)", line, re.I):
            chunks.append(line)
    chunk = "\n".join(chunks) if chunks else ""
    if not chunk:
        before_stop = re.split(r"止损|止盈", seg, maxsplit=1, flags=re.I)[0]
        chunk = before_stop
    prices: List[float] = []

    def _add(val: str) -> None:
        try:
            prices.append(float(val))
        except (TypeError, ValueError):
            pass

    # 显式「价格」触发（模型常用：价格 ≤ 2.80 元）
    for m2 in re.finditer(
        r"价格\s*[≥≤><=]+\s*(\d+(?:\.\d+)?)\s*元?",
        chunk,
        re.I,
    ):
        _add(m2.group(1))

    for m2 in re.finditer(
        r"回踩\s*(\d+(?:\.\d+)?)\s*[-~～]\s*(\d+(?:\.\d+)?)\s*元?",
        chunk,
        re.I,
    ):
        _add(m2.group(1))
        _add(m2.group(2))

    for m2 in re.finditer(
        r"突破[^；;。\n]{0,16}?(\d+(?:\.\d+)?)\s*元",
        chunk,
        re.I,
    ):
        _add(m2.group(1))

    # 无「价格」前缀时：仅认带「元」或紧跟「价」的阈值，避免误抓量比≥0.9
    if not prices:
        for m2 in re.finditer(
            r"(?:价|元)[^\d]{0,6}[≥≤><=]+\s*(\d+(?:\.\d+)?)",
            chunk,
            re.I,
        ):
            _add(m2.group(1))
        for m2 in re.finditer(
            r"[≥≤><=]+\s*(\d+(?:\.\d+)?)\s*元",
            chunk,
            re.I,
        ):
            _add(m2.group(1))

    # 去重保序
    seen: set[float] = set()
    out: List[float] = []
    for p in prices:
        if p not in seen:
            seen.add(p)
            out.append(p)
    return out


def _pool_ticket_sort_key(row: Dict[str, Any]) -> Tuple[int, float, float]:
    boards = _safe_int(row.get("boards")) or 0
    cp = _safe_float(row.get("change_pct")) or 0.0
    amount = _safe_float(row.get("amount")) or 0.0
    return (-boards, -cp, -amount)


def _merge_pool_row_fields(target: Dict[str, Any], source: Dict[str, Any]) -> Dict[str, Any]:
    for key in (
        "name",
        "change_pct",
        "boards",
        "industry",
        "amount",
        "turnover_rate",
        "break_count",
        "limit_stat",
        "price",
        "first_limit_time",
    ):
        if target.get(key) is None and source.get(key) is not None:
            target[key] = source.get(key)
    return target


def build_limit_pool_ticket_map(
    snapshot: Optional[Dict[str, Any]],
) -> Dict[str, Dict[str, Any]]:
    """信号日 T 涨停池：code → 涨跌幅/连板/行业/换手等（leaders 优先，池内补齐）。"""
    out: Dict[str, Dict[str, Any]] = {}
    snap = snapshot or {}
    bar_date = ""
    mf = snap.get("market_facts") if isinstance(snap.get("market_facts"), dict) else {}
    if isinstance(mf, dict):
        bar_date = str(mf.get("bar_date") or "").strip()[:10]
    if not bar_date:
        bar_date = str(
            snap.get("effective_trading_date") or snap.get("market_bar_date") or ""
        ).strip()[:10]

    lps = mf.get("limit_pool_summary") if isinstance(mf, dict) else {}
    if isinstance(lps, dict):
        for row in lps.get("leaders") or []:
            if not isinstance(row, dict):
                continue
            code = str(row.get("code") or "").strip().zfill(6)[-6:]
            if not code.isdigit():
                continue
            out[code] = {
                "name": str(row.get("name") or "").strip(),
                "change_pct": _safe_float(row.get("change_pct")),
                "boards": _safe_int(row.get("boards")),
                "industry": str(row.get("industry") or "").strip(),
                "amount": _safe_float(row.get("amount")),
                "turnover_rate": _safe_float(row.get("turnover_rate")),
                "break_count": _safe_int(row.get("break_count")),
                "limit_stat": str(row.get("limit_stat") or "").strip(),
                "price": _safe_float(row.get("price")),
                "first_limit_time": str(row.get("first_limit_time") or "").strip(),
            }

    if bar_date:
        try:
            from src.services.short_term_market_cache import load_market_snapshot

            cached = load_market_snapshot(bar_date)
            if cached:
                for row in cached.get("limit_up_pool") or []:
                    if not isinstance(row, dict):
                        continue
                    code = str(row.get("code") or "").strip().zfill(6)[-6:]
                    if not code.isdigit():
                        continue
                    cache_row = {
                        "name": str(row.get("name") or "").strip(),
                        "change_pct": _safe_float(row.get("change_pct")),
                        "boards": _safe_int(
                            row.get("consecutive_boards") or row.get("boards")
                        ),
                        "industry": str(row.get("industry") or "").strip(),
                        "amount": _safe_float(row.get("amount")),
                        "turnover_rate": _safe_float(row.get("turnover_rate")),
                        "break_count": _safe_int(row.get("break_count")),
                        "limit_stat": str(row.get("limit_stat") or "").strip(),
                        "price": _safe_float(row.get("price")),
                        "first_limit_time": str(row.get("first_limit_time") or "").strip(),
                    }
                    if code in out:
                        _merge_pool_row_fields(out[code], cache_row)
                        continue
                    out[code] = cache_row
        except Exception:
            pass
    return out


def _safe_float(val: Any) -> Optional[float]:
    try:
        if val is None:
            return None
        return float(val)
    except (TypeError, ValueError):
        return None


def _safe_int(val: Any) -> Optional[int]:
    try:
        if val is None:
            return None
        return int(val)
    except (TypeError, ValueError):
        return None


def format_signal_day_limit_pool_table(
    snapshot: Optional[Dict[str, Any]],
    *,
    max_rows: int = 32,
) -> str:
    """注入 Prompt：T 日收盘涨停池事实（防编造大跌）。"""
    pool = build_limit_pool_ticket_map(snapshot)
    if not pool:
        return ""
    bar_date = ""
    mf = (snapshot or {}).get("market_facts")
    if isinstance(mf, dict):
        bar_date = str(mf.get("bar_date") or "")
    if not bar_date:
        bar_date = str((snapshot or {}).get("effective_trading_date") or "")
    lines = [
        f"【信号日 T={bar_date} 收盘 · 涨停池事实 · 理由必须与下表一致】",
        "",
        "| 代码 | 名称 | T日涨幅% | 连板 | 行业 |",
        "| --- | --- | --- | --- | --- |",
    ]
    rows = sorted(
        pool.items(),
        key=lambda x: (-(x[1].get("boards") or 0), -(x[1].get("change_pct") or 0)),
    )
    n = 0
    for code, row in rows:
        if n >= max_rows:
            break
        cp = row.get("change_pct")
        boards = row.get("boards")
        cp_s = f"{cp:.2f}" if cp is not None else "—"
        bd_s = str(boards) if boards is not None else "—"
        lines.append(
            f"| {code} | {row.get('name') or '—'} | {cp_s} | {bd_s} | {row.get('industry') or '—'} |"
        )
        n += 1
    lines.append("")
    lines.append(
        "规则：T日涨幅≥9%或连板≥2 → 禁止写「大跌/收跌/跌幅X%低吸」；"
        "应写接力/趋势或换未涨停同板块票。执行在 **T+1** 早盘。"
    )
    return "\n".join(lines)


def _mini_skill_hint(bar_date: str, code: str) -> Optional[str]:
    """本地 skill 缓存摘要（无网络）；用于个股档案补充。"""
    if not bar_date:
        return None
    try:
        from src.services.short_term_stock_data_cache import load_stock_data_snapshot

        raw = load_stock_data_snapshot(bar_date, code)
        if not raw or not raw.get("ok"):
            return None
        quote = raw.get("quote") if isinstance(raw.get("quote"), dict) else {}
        ff = raw.get("fund_flow") if isinstance(raw.get("fund_flow"), dict) else {}
        parts: List[str] = []
        cp = quote.get("change_pct") or quote.get("pct_chg")
        if cp is not None:
            try:
                parts.append(f"quote涨跌幅{float(cp):+.2f}%")
            except (TypeError, ValueError):
                pass
        main_net = ff.get("main_net_inflow") or ff.get("main_net")
        if main_net is not None:
            parts.append(f"主力净流入{main_net}")
        return "；".join(parts) if parts else None
    except Exception:
        return None


def build_signal_day_stock_dossiers(
    snapshot: Optional[Dict[str, Any]],
    *,
    max_codes: int = 28,
) -> List[Dict[str, Any]]:
    """按行业排序的 T 日个股档案（程序事实，供模型写理由/对比）。"""
    pool = build_limit_pool_ticket_map(snapshot)
    if not pool:
        return []
    bar_date = ""
    mf = (snapshot or {}).get("market_facts")
    if isinstance(mf, dict):
        bar_date = str(mf.get("bar_date") or "").strip()[:10]
    if not bar_date:
        bar_date = str(
            (snapshot or {}).get("effective_trading_date")
            or (snapshot or {}).get("market_bar_date")
            or ""
        ).strip()[:10]

    ref_map = build_ref_price_map(snapshot)
    from collections import defaultdict

    by_industry: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for code, row in pool.items():
        ind = str(row.get("industry") or "未知").strip() or "未知"
        boards = _safe_int(row.get("boards")) or 0
        cp = _safe_float(row.get("change_pct"))
        limit_up = (cp is not None and cp >= 9.0) or boards >= 1
        play_hint = "接力/趋势" if boards >= 2 else ("接力" if limit_up else "低吸/潜伏")
        dossier: Dict[str, Any] = {
            "code": code,
            "name": row.get("name") or "",
            "industry": ind,
            "change_pct": cp,
            "boards": boards,
            "turnover_rate": row.get("turnover_rate"),
            "break_count": row.get("break_count"),
            "limit_stat": row.get("limit_stat"),
            "ref_price": ref_map.get(code),
            "limit_up": limit_up,
            "play_hint": play_hint,
        }
        skill_hint = _mini_skill_hint(bar_date, code)
        if skill_hint:
            dossier["skill_hint"] = skill_hint
        by_industry[ind].append(dossier)

    out: List[Dict[str, Any]] = []
    industries = sorted(
        by_industry.keys(),
        key=lambda k: (-len(by_industry[k]), k),
    )
    for ind in industries:
        ranked = sorted(by_industry[ind], key=lambda r: _pool_ticket_sort_key(r))
        for rank, item in enumerate(ranked, start=1):
            if len(out) >= max_codes:
                return out
            peer = ranked[1] if rank == 1 and len(ranked) > 1 else (
                ranked[0] if rank == 2 else None
            )
            entry = {**item, "industry_rank": rank}
            if peer:
                entry["sector_peer"] = {
                    "code": peer["code"],
                    "name": peer.get("name"),
                    "boards": peer.get("boards"),
                    "change_pct": peer.get("change_pct"),
                }
            out.append(entry)
    return out


def format_signal_day_stock_dossiers(
    snapshot: Optional[Dict[str, Any]],
    *,
    max_codes: int = 24,
) -> str:
    """注入 Prompt：T 日个股档案（须写入每只推荐票的 T日走势/理由）。"""
    dossiers = build_signal_day_stock_dossiers(snapshot, max_codes=max_codes)
    if not dossiers:
        return ""
    bar_date = ""
    mf = (snapshot or {}).get("market_facts")
    if isinstance(mf, dict):
        bar_date = str(mf.get("bar_date") or "")
    if not bar_date:
        bar_date = str((snapshot or {}).get("effective_trading_date") or "")
    lines = [
        f"【信号日 T={bar_date} · 个股档案 · 理由须引用下表数字】",
        "",
        "| 行业 | 代码 | 名称 | T涨幅% | 连板 | 换手% | 炸板 | 打法建议 | 板块内序 | 同板块对比 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for d in dossiers:
        cp = d.get("change_pct")
        cp_s = f"{cp:.2f}" if cp is not None else "—"
        tr = d.get("turnover_rate")
        tr_s = f"{tr:.2f}" if tr is not None else "—"
        br = d.get("break_count")
        br_s = str(br) if br is not None else "—"
        peer = d.get("sector_peer") if isinstance(d.get("sector_peer"), dict) else {}
        peer_s = "—"
        if peer.get("code"):
            pcp = peer.get("change_pct")
            pcp_s = f"{pcp:.2f}%" if pcp is not None else "?"
            peer_s = (
                f"弱选 {peer.get('code')} {peer.get('name')} "
                f"({peer.get('boards') or 0}板 {pcp_s})"
                if (d.get("industry_rank") or 0) == 1
                else f"龙头 {peer.get('code')} {peer.get('name')} "
                f"({peer.get('boards') or 0}板 {pcp_s})"
            )
        lines.append(
            f"| {d.get('industry') or '—'} | {d['code']} | {d.get('name') or '—'} | "
            f"{cp_s} | {d.get('boards') or 0} | {tr_s} | {br_s} | "
            f"{d.get('play_hint') or '—'} | #{d.get('industry_rank')} | {peer_s} |"
        )
    lines.extend(
        [
            "",
            "写作要求：每只推荐票必须先写 bullet「T日走势：」复述上表该行（涨幅%+连板+换手/炸板）；",
            "「理由」须说明为何选本票而非同板块对比列中的另一只；大盘/情绪每方向 ≤2 句。",
        ]
    )
    return "\n".join(lines)


def _extract_reason_text(segment: str) -> str:
    seg = segment or ""
    m = re.search(r"理由[：:]([^\n]+)", seg, re.I)
    if m:
        return m.group(1)
    m2 = _RE_TICKET_TABLE.search(seg)
    if m2 and m2.group(4):
        return str(m2.group(4)).strip()
    if _RE_T_DAY_FACT.search(seg):
        return seg
    return seg


def _reason_mentions_change_pct(reason: str, change_pct: float) -> bool:
    if change_pct is None:
        return True
    for m in re.finditer(r"([+\-−]?\d+(?:\.\d+)?)\s*%", reason or ""):
        try:
            val = float(m.group(1).replace("−", "-").replace("+", ""))
            if abs(abs(val) - abs(change_pct)) <= 0.65 or abs(val - change_pct) <= 0.65:
                return True
        except (TypeError, ValueError):
            continue
    return False


def _reason_mentions_boards(reason: str, boards: int) -> bool:
    if boards is None or boards <= 0:
        return bool(_RE_LIMIT_UP_FACT.search(reason or "")) or "涨" in (reason or "")
    text = reason or ""
    if boards == 1 and re.search(r"首板|1\s*连板|一板", text):
        return True
    for m in _RE_BOARD_MENTION.finditer(text):
        for g in m.groups():
            if g is None:
                continue
            try:
                if int(g) == boards:
                    return True
            except (TypeError, ValueError):
                continue
    if str(boards) in text and ("连板" in text or "板" in text):
        return True
    return False


def validate_ticket_cites_pool_facts(
    reco_text: str,
    pool_map: Dict[str, Dict[str, Any]],
) -> List[str]:
    """理由须含与池一致的 T 日涨幅% 与连板描述。"""
    if not pool_map:
        return []
    errors: List[str] = []
    for block in split_reco_direction_blocks(reco_text):
        for row in extract_ticket_segments(block):
            code = row["code"]
            facts = pool_map.get(code)
            if not facts:
                continue
            reason = _extract_reason_text(row["segment"])
            seg = row["segment"]
            cp = facts.get("change_pct")
            boards = facts.get("boards") or 0
            name = facts.get("name") or code
            if cp is not None and not _reason_mentions_change_pct(reason, float(cp)):
                if not _reason_mentions_change_pct(seg, float(cp)):
                    errors.append(
                        f"{code} {name}：理由须写明 T 日涨幅约 {cp:.2f}%"
                        f"（与涨停池一致，禁止编造）"
                    )
            if boards >= 1 and not _reason_mentions_boards(reason, int(boards)):
                if not _reason_mentions_boards(seg, int(boards)):
                    errors.append(
                        f"{code} {name}：理由须写明 T 日 {boards}连板/涨停事实"
                    )
            if not _RE_T_DAY_FACT.search(seg):
                errors.append(
                    f"{code} {name}：缺少「T日走势：」bullet（须复述档案表涨幅/连板/换手）"
                )
    return errors


def validate_direction_peer_contrast(reco_text: str) -> List[str]:
    """同方向两票须有一句板块内对比（互提或龙头/跟风关键词）。"""
    errors: List[str] = []
    for block in split_reco_direction_blocks(reco_text):
        tickets = extract_ticket_segments(block)
        if len(tickets) != 2:
            continue
        t0, t1 = tickets[0], tickets[1]
        blob = f"{t0['segment']}\n{t1['segment']}"
        c0, n0 = t0["code"], (t0.get("name") or "").strip()
        c1, n1 = t1["code"], (t1.get("name") or "").strip()
        has_cross = (
            c1 in t0["segment"]
            or c0 in t1["segment"]
            or (n1 and n1[:2] in t0["segment"])
            or (n0 and n0[:2] in t1["segment"])
            or bool(_RE_PEER_CONTRAST.search(blob))
        )
        if not has_cross:
            title = extract_direction_title(block)
            errors.append(
                f"方向「{title[:24]}…」两票须写板块内对比"
                f"（互提 {c0}/{c1} 或龙头/跟风/较弱等，禁止只写大盘）"
            )
    return errors


def validate_play_type_matches_pool(
    reco_text: str,
    pool_map: Dict[str, Dict[str, Any]],
) -> List[str]:
    """方向打法与池内形态：连板票方向不得标【低吸】【潜伏】。"""
    errors: List[str] = []
    for block in split_reco_direction_blocks(reco_text):
        play = _direction_play_type(block)
        if play not in ("低吸", "潜伏"):
            continue
        limit_up_count = 0
        for row in extract_ticket_segments(block):
            facts = pool_map.get(row["code"]) or {}
            boards = facts.get("boards") or 0
            cp = facts.get("change_pct")
            if (cp is not None and cp >= 9.0) or boards >= 1:
                limit_up_count += 1
        if limit_up_count >= 2:
            title = extract_direction_title(block)
            errors.append(
                f"方向「{title[:24]}…」标【{play}】但两票均在 T 日涨停池，"
                f"须改【接力】/【趋势】或换 T 日未涨停同板块票"
            )
    return errors


def _direction_play_type(block: str) -> str:
    m = _RE_PLAY_TYPE.search(block or "")
    return (m.group(1) if m else "").strip()


def validate_reco_vs_limit_pool(
    reco_text: str,
    pool_map: Dict[str, Dict[str, Any]],
) -> List[str]:
    """推荐叙述须与 T 日涨停池一致。"""
    if not pool_map:
        return []
    errors: List[str] = []
    for block in split_reco_direction_blocks(reco_text):
        play = _direction_play_type(block)
        for row in extract_ticket_segments(block):
            code = row["code"]
            facts = pool_map.get(code)
            if not facts:
                continue
            seg = row["segment"]
            cp = facts.get("change_pct")
            boards = facts.get("boards") or 0
            name = facts.get("name") or code
            limit_up_day = (cp is not None and cp >= 9.0) or boards >= 1
            decline_text = bool(_RE_DECLINE_NARRATIVE.search(seg))
            has_limit_narrative = bool(_RE_LIMIT_UP_FACT.search(seg))

            if limit_up_day and decline_text and not has_limit_narrative:
                cp_s = f"{cp:.2f}" if cp is not None else "?"
                errors.append(
                    f"{code} {name}：T日池内涨幅{cp_s}%/连板{boards}，"
                    f"禁止写大跌/收跌叙事（须写涨停/连板事实或换票）"
                )
            if boards >= 2 and play in ("低吸", "潜伏") and not has_limit_narrative:
                errors.append(
                    f"{code} {name}：T日{boards}连板，方向【{play}】不当，"
                    f"须改【接力】/【趋势】或换 T 日未连板票"
                )
    errors.extend(validate_play_type_matches_pool(reco_text, pool_map))
    return errors


def build_ref_price_map(snapshot: Optional[Dict[str, Any]]) -> Dict[str, float]:
    """从 leaders / 涨停池缓存构建 code→昨收(最新价)；leaders 优先于全池行。"""
    out: Dict[str, float] = {}
    snap = snapshot or {}
    bar_date = ""
    mf = snap.get("market_facts") if isinstance(snap.get("market_facts"), dict) else {}
    if isinstance(mf, dict):
        bar_date = str(mf.get("bar_date") or "").strip()[:10]
    if not bar_date:
        bar_date = str(
            snap.get("market_bar_date") or snap.get("effective_trading_date") or ""
        ).strip()[:10]

    lps = mf.get("limit_pool_summary") if isinstance(mf, dict) else {}
    if isinstance(lps, dict):
        for row in lps.get("leaders") or []:
            if not isinstance(row, dict):
                continue
            code = str(row.get("code") or "").strip().zfill(6)[-6:]
            price = row.get("price")
            if code.isdigit() and price is not None:
                try:
                    out[code] = float(price)
                except (TypeError, ValueError):
                    pass

    if bar_date:
        try:
            from src.services.short_term_market_cache import load_market_snapshot

            cached = load_market_snapshot(bar_date)
            if cached:
                for row in cached.get("limit_up_pool") or []:
                    if not isinstance(row, dict):
                        continue
                    code = str(row.get("code") or "").strip().zfill(6)[-6:]
                    price = row.get("price")
                    if not code.isdigit() or price is None:
                        continue
                    try:
                        p = float(price)
                    except (TypeError, ValueError):
                        continue
                    if code not in out:
                        out[code] = p
        except Exception:
            pass
    return out


def price_deviation_too_large(
    stated_prices: Sequence[float],
    ref_price: float,
    *,
    max_ratio: float = 0.15,
) -> bool:
    if ref_price <= 0 or not stated_prices:
        return False
    for p in stated_prices:
        if p <= 0:
            continue
        if abs(p - ref_price) / ref_price > max_ratio:
            return True
    return False


def _replace_buy_price_in_segment(segment: str, ref_price: float) -> str:
    """将分票段内「买点」行第一处价格阈值对齐为涨停池参考价。"""
    seg = segment or ""
    m = re.search(r"(买点[：:][^\n]+)", seg, re.I)
    if not m:
        return seg
    line = m.group(1)
    ref_s = f"{ref_price:.2f}".rstrip("0").rstrip(".")
    new_line, n = re.subn(
        r"(价格\s*[≥≤><=]+\s*)(\d+(?:\.\d+)?)",
        rf"\g<1>{ref_s}",
        line,
        count=1,
        flags=re.I,
    )
    if n == 0:
        new_line, n = re.subn(
            r"([≥≤><=]+\s*)(\d+(?:\.\d+)?)(\s*元)",
            rf"\g<1>{ref_s}\g<3>",
            line,
            count=1,
            flags=re.I,
        )
    if n == 0:
        return seg
    return seg[: m.start()] + new_line + seg[m.end() :]


def auto_align_buy_prices_in_reco(
    reco_text: str,
    ref_map: Dict[str, float],
) -> Tuple[str, int]:
    """按涨停池参考价修正各票买点主价；返回 (新文本, 修改票数)。"""
    if not (reco_text or "").strip() or not ref_map:
        return reco_text, 0
    changed = 0
    text = reco_text
    for block in split_reco_direction_blocks(text):
        new_block = block
        for row in extract_ticket_segments(block):
            ref = ref_map.get(row["code"])
            if ref is None or ref <= 0:
                continue
            new_seg = _replace_buy_price_in_segment(row["segment"], ref)
            if new_seg != row["segment"]:
                new_block = new_block.replace(row["segment"], new_seg, 1)
                changed += 1
        if new_block != block:
            text = text.replace(block, new_block, 1)
    return text, changed


def format_limit_pool_prices_for_prompt(
    snapshot: Optional[Dict[str, Any]],
    *,
    max_rows: int = 24,
) -> str:
    """注入 Prompt：候选票代码/名称/参考价，禁止模型自编偏离价位。"""
    from src.services.short_term_assistant_validate import build_limit_pool_name_map

    ref_map = build_ref_price_map(snapshot)
    name_map = build_limit_pool_name_map(snapshot)
    if not ref_map:
        return ""
    codes = list(ref_map.keys())
    if name_map:
        codes = sorted(
            set(codes) | set(name_map.keys()),
            key=lambda c: (c not in ref_map, c),
        )
    lines = [
        "【涨停池参考价 · 买点「价格≥」须用下表（±1% 内），禁止自编偏离价】",
        "",
        "| 代码 | 名称 | 参考价(元) |",
        "| --- | --- | --- |",
    ]
    n = 0
    for code in codes:
        if n >= max_rows:
            break
        ref = ref_map.get(code)
        if ref is None:
            continue
        name = (name_map.get(code) or "").strip() or "—"
        ref_s = f"{ref:.2f}".rstrip("0").rstrip(".")
        lines.append(f"| {code} | {name} | {ref_s} |")
        n += 1
    if n == 0:
        return ""
    lines.append("")
    lines.append(
        "写法示例：买点：09:35-10:00；价格≥{参考价}；量比≥1.0；形态：…"
        "（止损止盈可另算，勿在理由里写与上表矛盾的「昨收」）。"
    )
    return "\n".join(lines)


def validate_direction_sector_consistency(
    block: str,
    *,
    industry_map: Optional[Dict[str, str]] = None,
) -> List[str]:
    """同方向两票须同板块；禁止联动凑异板块。"""
    errors: List[str] = []
    title = extract_direction_title(block)
    theme_sectors = direction_theme_sectors(title)
    tickets = extract_ticket_segments(block)
    if len(tickets) != 2:
        if tickets:
            errors.append(f"方向「{title[:24]}…」须 exactly 2 只推荐票，当前 {len(tickets)} 只")
        return errors

    stock_sectors: List[Set[str]] = []
    for row in tickets:
        ind = (industry_map or {}).get(row["code"], "")
        ss = infer_stock_sectors(row["code"], row["name"], industry=ind)
        stock_sectors.append(ss)

    s0, s1 = stock_sectors[0], stock_sectors[1]
    if s0 and s1 and not sectors_overlap(s0, s1):
        errors.append(
            f"方向「{title[:28]}…」两票板块不一致："
            f"{tickets[0]['code']} {tickets[0]['name']} vs "
            f"{tickets[1]['code']} {tickets[1]['name']}（须同板块成对，禁止跨板块凑数）"
        )

    if theme_sectors:
        for row, ss in zip(tickets, stock_sectors):
            if ss and not sectors_overlap(theme_sectors, ss):
                errors.append(
                    f"方向标题与票不匹配：「{title[:24]}…」含 "
                    f"{row['code']} {row['name']}（主题板块与个股不符）"
                )

    seg2 = tickets[1]["segment"]
    if _RE_CROSS_SECTOR_FILLER.search(seg2) and not sectors_overlap(s0, s1):
        errors.append(
            f"禁止用「联动/配套/支撑」塞异板块票：{tickets[1]['code']} {tickets[1]['name']}"
        )

    return errors


def validate_per_ticket_structure(reco_text: str) -> List[str]:
    """6 票须各有一套理由+买点+止损止盈。"""
    errors: List[str] = []
    for block in split_reco_direction_blocks(reco_text):
        title = extract_direction_title(block)
        for row in extract_ticket_segments(block):
            if not ticket_segment_has_executable(row["segment"], row["code"]):
                errors.append(
                    f"{row['code']} {row['name']} 缺少独立理由/买点(时间+量比+价格)/止损止盈"
                    f"（方向：{title[:20]}…）"
                )
    return errors


def build_industry_map(snapshot: Optional[Dict[str, Any]]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    snap = snapshot or {}
    bar_date = ""
    mf = snap.get("market_facts") if isinstance(snap.get("market_facts"), dict) else {}
    if isinstance(mf, dict):
        bar_date = str(mf.get("bar_date") or "").strip()[:10]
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
                        out[code] = ind
        except Exception:
            pass
    lps = mf.get("limit_pool_summary") if isinstance(mf, dict) else {}
    if isinstance(lps, dict):
        for row in lps.get("leaders") or []:
            if not isinstance(row, dict):
                continue
            code = str(row.get("code") or "").strip().zfill(6)[-6:]
            ind = str(row.get("industry") or "").strip()
            if code.isdigit() and ind and code not in out:
                out[code] = ind
    return out
