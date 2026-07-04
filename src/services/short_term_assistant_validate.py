# -*- coding: utf-8 -*-
"""小助手实战产出后验：结构、去重、代码名称、买点可执行性。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from src.core.core_analysis_prompt import is_practice_recommendation_query
from src.services.practice_reco_structure import (
    auto_align_buy_prices_in_reco,
    build_industry_map,
    build_limit_pool_ticket_map,
    build_ref_price_map,
    count_per_ticket_executable_blocks,
    extract_primary_buy_price_from_segment,
    extract_ticket_segments,
    format_limit_pool_prices_for_prompt,
    price_deviation_too_large,
    split_reco_direction_blocks,
    validate_direction_peer_contrast,
    validate_direction_sector_consistency,
    validate_per_ticket_structure,
    validate_reco_vs_limit_pool,
    validate_ticket_cites_pool_facts,
)
from src.services.short_term_assistant_practice import (
    _RE_RECO_TICKET,
    _RE_SECTION_RECO,
    split_practice_sections,
)

_RE_DIRECTION = re.compile(
    r"(?:#{1,6}\s*)?方向\s*[1-9]\d*\s*[：:【]",
    re.I,
)
_RE_BUY_POINT = re.compile(
    r"(?:\*{1,2})?\s*买点条件\s*(?:\*{1,2})?\s*[：:]",
    re.I,
)
_RE_TIME_WINDOW = re.compile(
    r"(?:0?9|1[0-4])\s*[：:]\s*\d{2}\s*[-~～至]\s*(?:0?9|1[0-4])\s*[：:]\d{2}|"
    r"(?:09|10|11|13|14)\s*[：:]\d{2}",
    re.I,
)
_RE_VOLUME_RATIO = re.compile(r"量比\s*[≥≤><=]+\s*[\d.]+|[\d.]+\s*且\s*≤\s*[\d.]+", re.I)
_RE_FILLER = re.compile(r"同上|双倍仓位", re.I)
_RE_CODE_NAME = re.compile(r"(\d{6})\s*([^\n（(]+)?")
_RE_CONTINUITY_EVIDENCE = re.compile(r"持续性证据", re.I)
_RE_PLAY_IN_TITLE = re.compile(r"方向\s*\d+[^\n]*【\s*([^】]+)\s*】", re.I)


def extract_all_reco_tickets(text: str) -> List[Tuple[str, str]]:
    """提取全部推荐票（含重复），返回 [(code, name), ...]。"""
    from src.services.practice_reco_structure import (
        _RE_TICKET_TABLE,
        extract_ticket_segments,
        split_reco_direction_blocks,
    )

    out: List[Tuple[str, str]] = []
    blocks = split_reco_direction_blocks(text or "")
    if blocks:
        for block in blocks:
            for row in extract_ticket_segments(block):
                out.append((row["code"], row["name"]))
        if out:
            return out
    for m in _RE_RECO_TICKET.finditer(text or ""):
        out.append((m.group(1), (m.group(2) or "").strip()))
    for m in _RE_TICKET_TABLE.finditer(text or ""):
        out.append((m.group(2), (m.group(3) or "").strip()))
    return out


def _norm_name(name: str) -> str:
    s = re.sub(r"\s+", "", (name or "").strip())
    return s.replace("Ａ", "A").replace("Ｂ", "B").replace("*", "")


def names_compatible(stated: str, canonical: str) -> bool:
    """ stated 与涨停池 canonical 名称是否可视为同一只票。"""
    a, b = _norm_name(stated), _norm_name(canonical)
    if not a or not b:
        return False
    if a == b or a in b or b in a:
        return True
    if len(a) >= 2 and len(b) >= 2 and a[:2] == b[:2]:
        return True
    return False


def build_limit_pool_name_map(snapshot: Optional[Dict[str, Any]]) -> Dict[str, str]:
    """从 market_facts / 本地涨停池缓存构建 code→名称对照表。"""
    out: Dict[str, str] = {}
    snap = snapshot or {}
    mf = snap.get("market_facts") if isinstance(snap.get("market_facts"), dict) else {}
    if not mf and isinstance(snap.get("board_ladder"), dict):
        mf = snap

    ladder = mf.get("board_ladder") if isinstance(mf, dict) else None
    if isinstance(ladder, dict):
        for tier in ladder.get("ladder") or []:
            if not isinstance(tier, dict):
                continue
            for stock in tier.get("stocks") or []:
                if not isinstance(stock, dict):
                    continue
                code = str(stock.get("code") or "").strip().zfill(6)[-6:]
                name = str(stock.get("name") or "").strip()
                if code.isdigit() and name:
                    out[code] = name

    bar_date = ""
    if isinstance(mf, dict):
        bar_date = str(mf.get("bar_date") or "").strip()[:10]
    if not bar_date:
        bar_date = str(
            snap.get("market_bar_date") or snap.get("effective_trading_date") or ""
        ).strip()[:10]

    if bar_date:
        try:
            from src.services.short_term_market_cache import load_market_snapshot

            cached = load_market_snapshot(bar_date)
            if cached:
                for row in cached.get("limit_up_pool") or []:
                    if not isinstance(row, dict):
                        continue
                    code = str(row.get("code") or "").strip().zfill(6)[-6:]
                    name = str(row.get("name") or "").strip()
                    if code.isdigit() and name:
                        out[code] = name
        except Exception:
            pass

    return out


@dataclass
class PracticeValidationResult:
    ok: bool
    errors: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    direction_count: int = 0
    ticket_count: int = 0
    unique_code_count: int = 0
    buy_point_count: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ok": self.ok,
            "errors": list(self.errors),
            "warnings": list(self.warnings),
            "direction_count": self.direction_count,
            "ticket_count": self.ticket_count,
            "unique_code_count": self.unique_code_count,
            "buy_point_count": self.buy_point_count,
        }


def _count_buy_points_with_rules(reco_text: str) -> int:
    """统计含时间窗与量比要求的买点条件条数（支持每票子 bullet）。"""
    if not reco_text:
        return 0
    n = 0
    for m in re.finditer(
        r"(?:\*{1,2})?\s*买点条件\s*(?:\*{1,2})?\s*[：:]",
        reco_text,
        re.I,
    ):
        segment = reco_text[m.start() : m.start() + 400]
        time_ok = bool(
            re.search(
                r"时间窗|(?:0?9|1[0-4])\s*[：:]\s*\d{2}",
                segment,
                re.I,
            )
        )
        vol_ok = bool(re.search(r"量比", segment, re.I))
        if time_ok and vol_ok:
            n += 1
    return n


def validate_assistant_practice_output(
    content: str,
    *,
    message: str = "",
    snapshot: Optional[Dict[str, Any]] = None,
    strict: Optional[bool] = None,
    practice_lite: bool = False,
    practice_append_only: bool = False,
) -> PracticeValidationResult:
    """
    后验小助手实战产出。

    strict=True（默认）：次日/推荐/实战类问题启用完整校验；
    strict=False：仅做轻量检查。
    """
    body = (content or "").strip()
    msg = (message or "").strip()
    if strict is None:
        strict = is_practice_recommendation_query(msg)

    result = PracticeValidationResult(ok=True)
    if not body or body.startswith("⚠️"):
        result.ok = False
        result.errors.append("正文为空或为错误提示")
        return result

    if practice_append_only:
        from src.services.short_term_assistant_practice import (
            practice_reco_text_for_validation,
        )

        reco_text = practice_reco_text_for_validation(
            body, practice_append_only=True
        )
    else:
        _, reco_part = split_practice_sections(body)
        reco_text = reco_part or body

    result.direction_count = len(_RE_DIRECTION.findall(reco_text))
    tickets = extract_all_reco_tickets(reco_text)
    result.ticket_count = len(tickets)
    codes = [c for c, _ in tickets]
    unique = list(dict.fromkeys(codes))
    result.unique_code_count = len(unique)
    result.buy_point_count = max(
        _count_buy_points_with_rules(reco_text),
        count_per_ticket_executable_blocks(reco_text),
    )

    if not strict:
        if result.ticket_count < 2:
            result.warnings.append("推荐票少于 2 只")
        return result

    if (
        not _RE_SECTION_RECO.search(body)
        and "次日实战推荐" not in body
        and not (
            practice_append_only
            and result.direction_count >= 3
            and result.ticket_count >= 6
        )
    ):
        result.errors.append("缺少「三、次日实战推荐」章节")

    if not practice_lite and not practice_append_only and "资金轮动与跷跷板" not in body:
        result.errors.append("大盘分析缺少「资金轮动与跷跷板」")

    if result.direction_count < 3:
        result.errors.append(
            f"方向数不足：当前 {result.direction_count}，要求 ≥3（方向1/2/3：…）"
        )

    if result.ticket_count < 6:
        result.errors.append(
            f"推荐票条目不足：当前 {result.ticket_count}，要求 6 条（3 方向 × 2 票）"
        )

    dup_codes = sorted({c for c in codes if codes.count(c) > 1})
    if dup_codes:
        result.errors.append(f"跨方向重复代码：{', '.join(dup_codes)}")

    if _RE_FILLER.search(reco_text):
        result.errors.append("存在「同上」「双倍仓位」等凑数表述")

    per_ticket_ops = count_per_ticket_executable_blocks(reco_text)
    ticket_structure_errors = validate_per_ticket_structure(reco_text)
    if per_ticket_ops < 6:
        if ticket_structure_errors:
            for err in ticket_structure_errors[:6]:
                if err not in result.errors:
                    result.errors.append(err)
        else:
            result.errors.append(
                f"分票可执行买点不足：当前 {per_ticket_ops}/6"
                "（每只票须独立理由+买点+止损止盈）"
            )
    elif result.buy_point_count < 3:
        result.errors.append(
            f"可执行买点不足：当前 {result.buy_point_count}，要求 ≥3（含时间窗+量比）"
        )

    industry_map = build_industry_map(snapshot)
    for block in split_reco_direction_blocks(reco_text):
        for err in validate_direction_sector_consistency(
            block, industry_map=industry_map
        ):
            result.errors.append(err)

    pool_map = build_limit_pool_ticket_map(snapshot)
    for err in validate_reco_vs_limit_pool(reco_text, pool_map):
        if err not in result.errors:
            result.errors.append(err)
    for err in validate_ticket_cites_pool_facts(reco_text, pool_map):
        if err not in result.errors:
            result.errors.append(err)
    for err in validate_direction_peer_contrast(reco_text):
        if err not in result.errors:
            result.errors.append(err)

    if practice_append_only:
        if pool_map:
            non_limit_codes = [c for c in unique if c not in pool_map]
            if len(non_limit_codes) < 4:
                result.errors.append(
                    f"非涨停趋势票不足：当前 {len(non_limit_codes)}/6，要求至少 4 只非涨停票"
                )

        blocks = split_reco_direction_blocks(reco_text)
        if blocks:
            plays: List[str] = []
            for block in blocks:
                m_play = _RE_PLAY_IN_TITLE.search(block)
                plays.append((m_play.group(1) if m_play else "").strip())
                if not _RE_CONTINUITY_EVIDENCE.search(block):
                    title = re.search(r"方向\s*\d+[^\n]*", block, re.I)
                    title_s = title.group(0) if title else "方向"
                    result.errors.append(
                        f"{title_s} 缺少「持续性证据」小节（须含资金/新闻/量价连续性）"
                    )
                else:
                    m = re.search(
                        r"持续性证据[：:]?([\s\S]{0,220})",
                        block,
                        re.I,
                    )
                    blob = m.group(1) if m else block
                    missing = [
                        k for k in ("资金", "新闻", "量价") if k not in blob
                    ]
                    if missing:
                        result.errors.append(
                            f"方向持续性证据不完整：缺少 {','.join(missing)}"
                        )
            valid_plays = [p for p in plays if p]
            if valid_plays and all("接力" in p for p in valid_plays):
                result.errors.append("方向打法不合规：不得全方向【接力】，至少包含趋势/低吸方向")

    ref_prices = build_ref_price_map(snapshot)
    for block in split_reco_direction_blocks(reco_text):
        for row in extract_ticket_segments(block):
            code = row["code"]
            ref = ref_prices.get(code)
            if ref is None:
                continue
            stated = extract_primary_buy_price_from_segment(row["segment"])
            if stated is None:
                continue
            if price_deviation_too_large([stated], ref):
                result.errors.append(
                    f"{code} 买点主价 {stated:.2f} 元与涨停池参考价 {ref:.2f} 元"
                    f"偏差 >15%（须用注入的涨停池参考价表）"
                )

    name_map = build_limit_pool_name_map(snapshot)
    for code, stated_name in tickets:
        canonical = name_map.get(code)
        if not canonical:
            result.warnings.append(f"{code} 不在当日涨停池，请人工核对名称与逻辑")
            continue
        if stated_name and not names_compatible(stated_name, canonical):
            result.errors.append(
                f"代码名称张冠李戴：{code} 写为「{stated_name.strip()}」，"
                f"涨停池为「{canonical}」"
            )

    _check_news_message_citations(reco_text, snapshot, result, practice_append_only=practice_append_only)

    if result.errors:
        result.ok = False
    return result


def try_auto_align_practice_prices(
    reco_text: str,
    snapshot: Optional[Dict[str, Any]],
) -> Tuple[str, bool]:
    """仅纠正买点主价；若纠正后可通过价差类错误则返回 ok。"""
    ref_map = build_ref_price_map(snapshot)
    if not ref_map:
        return reco_text, False
    aligned, n = auto_align_buy_prices_in_reco(reco_text, ref_map)
    return aligned, n > 0


def _check_news_message_citations(
    reco_text: str,
    snapshot: Optional[Dict[str, Any]],
    result: PracticeValidationResult,
    *,
    practice_append_only: bool = False,
) -> None:
    """推荐段须引用 enrich 快讯标题（append 模式）。"""
    if not practice_append_only:
        return
    snap = snapshot or {}
    overlay = snap.get("post_bar_news_overlay")
    if not isinstance(overlay, dict):
        overlay = {}
    analysis = overlay.get("analysis") if isinstance(overlay.get("analysis"), dict) else {}
    titles = [
        str(t).strip()
        for t in (analysis.get("must_cite_titles") or [])
        if str(t).strip()
    ]
    if not titles:
        blocks = analysis.get("sector_blocks") or []
        for b in blocks:
            for row in b.get("items") or []:
                if isinstance(row, dict) and row.get("title"):
                    titles.append(str(row["title"]).strip())
    if not titles:
        return

    cited = 0
    for title in titles[:12]:
        probe = title[:12] if len(title) > 12 else title
        if probe and probe in reco_text:
            cited += 1
    if cited < 1:
        result.errors.append(
            "推荐段未引用【休市消息面 enrich】中的具体新闻标题（要求 ≥1 条）"
        )

    blocks = analysis.get("sector_blocks") or []
    if blocks and result.direction_count >= 1:
        top_block = blocks[0] if isinstance(blocks[0], dict) else {}
        verdict = str(top_block.get("verdict") or "")
        m_dir = re.search(
            r"方向\s*1[^\n]*?(?:【[^】]+】)?([^\n：:]{2,16})",
            reco_text,
            re.I,
        )
        dir1_hint = (m_dir.group(1) if m_dir else "").strip()
        sector = str(top_block.get("sector") or "")
        if "净利空" in verdict and sector and sector[:2] in dir1_hint:
            result.errors.append(
                f"方向一不得主攻 enrich 净利空板块「{sector}」，须观察/降仓并引用利空标题"
            )


def build_validation_retry_prompt(
    vr: PracticeValidationResult,
    *,
    market_only: bool = False,
    practice_append_only: bool = False,
    snapshot: Optional[Dict[str, Any]] = None,
) -> str:
    """质检未通过时，追加给模型的修正指令。"""
    lines = [
        "【产出质检未通过 · 请修正后完整输出】",
        "",
    ]
    if market_only:
        lines.append("本次为**极致复盘（八节 · 纯大盘）**：重写完整八节，**不要**荐股、决策指向、明日跟踪。")
    elif practice_append_only:
        lines.append(
            "本次**仅修正「三、次日实战推荐」**：大盘八节已在 assistant_market 归档，"
            "**禁止**重写第一～八节、**禁止**重拉大盘工具链；"
            "只输出推荐段 + 操作纪律 + 依据说明。"
        )
    else:
        lines.append("以下问题必须全部修正（可保留已合格的大盘分析，但须重写「三、次日实战推荐」）：")
    for i, err in enumerate(vr.errors, 1):
        lines.append(f"{i}. {err}")
    if vr.warnings:
        lines.append("")
        lines.append("【警告 · 建议一并修正】")
        for w in vr.warnings[:6]:
            lines.append(f"- {w}")
    if market_only:
        lines.extend(
            [
                "",
                "硬性要求：完整八节（一客观→二资金→三板块→四情景→五风险→六外部→七总结→八依据）；",
                "第一节成交额写 market_stats.total_amount（建议 33404 亿元，勿在数字中间加空格）；",
                "第二节含资金真实意图；第四节须 A/B/C 三种情景（A. 或 A – 均可）+概率+触发；",
                "第六节含外部观点对照；",
                "禁止：决策指向、明日跟踪、实战推荐、仓位纪律、总仓、单票/价位/个股名。",
            ]
        )
    else:
        lines.extend(
            [
                "",
                "硬性要求：≥3 个方向；每方向 exactly 2 只票、须同板块；6 只代码全局不重复；",
                "每只票独立一套：T日走势 + 持续性证据(资金/新闻/量价) + 理由 + 买点(时间+价格+量比) + 止损/止盈；禁止共用买点套两票；",
                "理由须含档案表一致的 T 日涨幅% 与连板数；同方向两票须写板块内对比（龙头/跟风/较弱）；",
                "非打板约束：6票至少4票非涨停，且不得全方向接力；",
                "禁止「联动/配套/支撑」塞异板块票；代码+名称须与涨停池一致；",
                "须引用 enrich 新闻标题 ≥1 条；净利空板块勿作方向一主攻。",
                "严格使用模板：方向N / 推荐票1 / T日走势 / 理由 / 买点 / 止损止盈 分票 bullet。",
            ]
        )
        price_hints = _price_retry_hints(vr, snapshot=snapshot)
        if price_hints:
            lines.append("")
            lines.append(price_hints)
    return "\n".join(lines)


def _price_retry_hints(
    vr: PracticeValidationResult,
    *,
    snapshot: Optional[Dict[str, Any]] = None,
) -> str:
    errs = [e for e in (vr.errors or []) if "买点主价" in e or "涨停池参考价" in e]
    if not errs:
        return ""
    ref_map = build_ref_price_map(snapshot)
    if not ref_map:
        return "买点价须与涨停池参考价一致，请读取上方【涨停池参考价】表。"
    lines = ["【涨停池参考价 · 修正买点时必用】"]
    for err in errs[:6]:
        m = re.search(r"^(\d{6})\s", err)
        if not m:
            continue
        code = m.group(1)
        ref = ref_map.get(code)
        if ref is not None:
            lines.append(f"- {code}：买点「价格≥」请写 {ref:.2f} 元（±1% 内）")
    return "\n".join(lines)


_MARKET_SECTION_MARKERS = (
    "资金轮动与跷跷板",
    "一、客观数据",
    "## 一、",
    "### 一、",
    "**一、",
    "指数全景",
)


_RE_MARKET_SECTION_CHECKS: Sequence[Tuple[str, str]] = (
    (r"(?:三、|###\s*三、|板块轮动.*新闻)", "缺少「三、板块轮动与新闻驱动」"),
    (
        r"(?:四、|###\s*四、|情绪.*(?:情景|阶段|预测))",
        "缺少「四、情绪阶段与明日情景预测」",
    ),
    (r"(?:五、|###\s*五、|风险提示)", "缺少「五、风险提示」"),
    (r"(?:六、|###\s*六、|外部观点对照|外部观点)", "缺少「六、外部观点对照」"),
    (r"(?:七、|###\s*七、|总结)", "缺少「七、总结」"),
    (r"(?:八、|###\s*八、|依据说明)", "缺少「八、依据说明」"),
)

_RE_MARKET_FORBIDDEN_PHRASES: Sequence[Tuple[str, str]] = (
    (r"决策指向", "禁止出现「决策指向」章节或表述"),
    (r"明日跟踪", "禁止出现「明日跟踪」清单"),
    (r"实战推荐", "禁止出现「实战推荐」"),
    (r"仓位与参与纪律", "禁止出现「仓位与参与纪律」"),
    (r"总仓上限|总仓≤|总仓\s*≤", "禁止出现总仓/仓位上限建议"),
    (r"三、次日实战推荐", "禁止「三、次日实战推荐」"),
)

_RE_INDEX_PRICE_ERROR = re.compile(
    r"上证指数[^\n|]{0,30}(?:\|\s*)?(\d{1,3}(?:\.\d+)?)",
    re.I,
)
_RE_SH_INDEX_CLOSE = re.compile(
    r"上证指数[^\n]{0,60}?(?:收盘|点位|点|last_close)[^\d]{0,24}(\d{3,5}(?:\.\d+)?)",
    re.I,
)
_RE_TABLE_SH_CLOSE = re.compile(
    r"\|\s*\*\*收盘点位\*\*[^\n]*\|\s*(?:\*\*)?(\d+(?:\.\d+)?)",
    re.I,
)
_RE_TURNOVER_FULL_MARKET = re.compile(
    r"(?:全市场|两市|总)成交额[^\n]{0,120}",
    re.I,
)
_RE_TURNOVER_NUMBER = re.compile(
    r"([\d][\d\s,\u202f\u00a0]{0,24}\d(?:\.\d+)?|\d{4,6}(?:\.\d+)?)\s*亿",
    re.I,
)
_RE_SCENARIO_ROW = re.compile(
    r"(?:^|[\n|])\s*(?:\*\*)?[ABCabc]\s*[.\-–—]\s*",
    re.M,
)
_RE_SECTION_ONE = re.compile(
    r"(?:###\s*)?一[、.][^\n]*\n(.*?)(?=(?:###\s*)?二[、.]|$)",
    re.S | re.I,
)
_RE_MONEY_FLOW_CONTEXT = re.compile(r"主力|净流入|净流出|北向|净卖|净买|retail", re.I)
_RE_QC_FOOTER = re.compile(
    r"\n---\n+\s*⚠️\s*\*?\*?产出质检[\s\S]*$",
    re.I,
)
_RE_MARKET_REVIEW_TITLE_DATE = re.compile(
    r"\*\*极致复盘（(\d{4})[‑-](\d{2})[‑-](\d{2})）\*\*"
)
_RE_CAUSAL_MARKERS = re.compile(r"因为|所以|→|导致|因.*故")
_RE_SECTOR_NEWS = re.compile(r"【新闻驱动】|\*\*新闻驱动\*\*")
_RE_SECTOR_FLOW = re.compile(r"【资金逻辑】|\*\*资金逻辑\*\*")
_RE_SECTOR_CAUSAL = re.compile(r"【因果链】|\*\*因果链\*\*")


def strip_assistant_qc_footer(content: str) -> str:
    """移除正文末尾质检 footer，避免污染展示与归档。"""
    text = (content or "").strip()
    if not text:
        return ""
    m = _RE_QC_FOOTER.search(text)
    if m:
        return text[: m.start()].rstrip()
    marker = "⚠️ **产出质检"
    if marker in text:
        idx = text.rfind(marker)
        if idx > len(text) * 0.5:
            return text[:idx].rstrip().rstrip("-").rstrip()
    return text


def _looks_truncated_market_output(body: str) -> bool:
    tail = (body or "").rstrip()
    if not tail:
        return True
    if tail.endswith("..") or tail.endswith("..."):
        return True
    if re.search(r"(?:^|\n)\s*[-*]\s*\*\*[^\n*]{0,40}$", tail):
        return True
    if re.search(r"\*\*\s*$", tail):
        return True
    return False


def build_continuation_retry_prompt(partial_content: str, *, chunk: str = "all") -> str:
    snippet = (partial_content or "").rstrip()
    excerpt = snippet[-240:] if len(snippet) > 240 else snippet
    chunk_specs = {
        "12": (
            "请**只写**「一、客观数据与多周期对比」与「二、资金行为与核心矛盾」。"
            "第一节全市场成交额**只写** market_stats.total_amount 一行（15000~50000 亿），"
            "**禁止** indices.amount_yi；日涨跌幅用 change_pct，勿混 5日/20日。"
            "第二节必须含「### 资金轮动与跷跷板」+ 独立行「资金真实意图：…」；"
            "主力/北向/游资、流出→流入、抽血多步因果、今日最大矛盾；每点用因为…所以…。"
            "用 bullet，不要大表格；每节约 400~600 字。"
        ),
        "34": (
            "前文已有第一、二节。请**只写**「三、板块轮动与新闻驱动」与"
            "「四、情绪阶段与明日情景预测」。"
            "Top5 涨+跌；每板块【新闻驱动】【资金逻辑】【因果链】；"
            "第四节 A/B/C 三种情景+概率+触发+市场含义（可用 A. 或 A – 表格行）；"
            "触发条件勿与「成交额」写在同一表格单元（勿用 <br> 拼接主力净流入阈值）。不要重复前文。"
        ),
        "5678": (
            "前文已有第一至四节。请**只写**第五至八节："
            "「五、风险提示」+「六、外部观点对照」（须基于 search_market_review）+"
            "「七、总结」+「八、依据说明」。"
            "禁止决策指向、明日跟踪、实战推荐、仓位纪律、总仓。"
        ),
        "5": (
            "前文已有第一至四节。请**只写**第五至八节（风险+外部对照+总结+依据）。"
            "不要任何股票代码、决策指向、明日跟踪。"
        ),
        "all": (
            "请从断点继续：补全第二至八节（资金深度因果→板块→情景→风险→"
            "外部对照→总结→依据说明）。"
        ),
    }
    task = chunk_specs.get(chunk, chunk_specs["all"])
    return (
        "【分段续写 · 非荐股稿】\n"
        f"你已写出的末尾：…{excerpt}\n\n"
        f"{task}\n"
        "**不要**写「三、次日实战推荐」或任何 6 位股票代码；"
        "**不要**重复已写章节标题下的内容。"
    )


def pick_market_only_continuation_chunk(body: str, vr: "PracticeValidationResult") -> str:
    """按缺失章节选择下一段续写（避免一次要求写六节导致再次截断）。"""
    text = body or ""
    if "资金轮动与跷跷板" not in text or len(text) < 400:
        return "12"
    if not re.search(r"(?:三、|板块轮动)", text, re.I):
        return "34"
    if not re.search(r"(?:四、|情绪.*(?:情景|阶段|预测))", text, re.I):
        return "34"
    if not re.search(r"(?:五、|风险提示)", text, re.I):
        return "5678"
    if not re.search(r"(?:七、|总结)", text, re.I):
        return "5678"
    if vr.errors:
        return "5"
    return "all"


def merge_continued_market_content(head: str, tail: str) -> str:
    h = (head or "").rstrip()
    t = (tail or "").strip()
    if not t:
        return h
    return f"{h}\n\n{t}"


def _detect_index_price_errors(body: str) -> List[str]:
    """检测输出中把上证指数收盘点位写成个股价或表格填错的低级错误。"""
    errors: List[str] = []
    text = body or ""

    if re.search(r"上证[^0-9\n]{0,20}(?:10|11|12)\.\d+\s*点", text, re.I):
        errors.append(
            "上证指数出现 10~12 元级个股价；须用 market_facts.indices 或 period_returns.last_close"
        )
        return errors

    for m in _RE_SH_INDEX_CLOSE.finditer(text):
        try:
            val = float(m.group(1))
        except (TypeError, ValueError):
            continue
        if val < 2000 or val > 7000:
            errors.append(
                f"上证指数收盘点位异常（{val}），应为 2000~6000；"
                "须用 get_market_facts.indices 中 status=ok 或 period_returns.last_close"
            )
            return errors

    m = _RE_TABLE_SH_CLOSE.search(text)
    if m:
        try:
            val = float(m.group(1))
        except (TypeError, ValueError):
            val = 0.0
        if val < 2000:
            errors.append(
                f"表格「收盘点位」上证列异常（{val}），应为 ~4000 点；"
                "禁止误填涨跌幅或分项成交额"
            )
            return errors

    # 常见 LLM 列错位：把创业板指 5日 +2.53% 填进上证日涨幅
    if re.search(r"上证指数.{0,160}日涨.{0,60}?\+2\.53\s*%", text, re.I | re.S):
        if re.search(r"创业板指.{0,160}5日.{0,60}?\+2\.53", text, re.I | re.S):
            errors.append(
                "上证指数日涨幅 +2.53% 疑似误填创业板指 5日涨幅；"
                "须用 indices.change_pct（= period_returns.vs_prev_day_pct）"
            )
            return errors

    # 同一报告内第一节与第二节上证涨跌幅自相矛盾
    sec1 = re.search(
        r"上证指数.{0,160}日涨.{0,20}?([+\-−]?\d+\.?\d*)\s*%",
        text,
        re.I | re.S,
    )
    sec2 = re.search(r"上证[‑\-−](\d+\.?\d*)\s*%", text)
    if sec1 and sec2:
        try:
            v1 = float(sec1.group(1))
            v2 = -float(sec2.group(1))
            if abs(v1 - v2) > 0.5:
                errors.append(
                    f"上证指数日涨幅前后不一致（第一节 {v1:+.2f}% vs 正文 {v2:+.2f}%）；"
                    "须统一使用 market_facts.indices.change_pct"
                )
        except (TypeError, ValueError):
            pass

    return errors


def _parse_turnover_yi(raw: str) -> float:
    """解析带千分位空格/逗号的成交额（如 33 405 亿、33 405 亿）。"""
    cleaned = re.sub(r"[\s,\u202f\u00a0]", "", raw or "")
    return float(cleaned)


def _normalize_turnover_text(body: str) -> str:
    """表格 <br> 会把多行压成一行，导致「成交额…主力净流入200亿」被误读为成交额。"""
    text = body or ""
    return re.sub(r"<br\s*/?>", "\n", text, flags=re.I)


def _turnover_amount_from_line(line: str) -> Optional[float]:
    """从一行文本解析「…亿」成交额；优先取合并后 ≥500 的合理全市场值，避免误读 404.5。"""
    if not line:
        return None
    candidates: List[float] = []
    for m in re.finditer(
        r"([\d][\d\s,\u202f\u00a0]{0,24}\d(?:\.\d+)?|\d+(?:\.\d+)?)\s*亿",
        line,
    ):
        try:
            candidates.append(_parse_turnover_yi(m.group(1)))
        except (TypeError, ValueError):
            continue
    if not candidates:
        return None
    valid = [c for c in candidates if c >= 500]
    if valid:
        return max(valid)
    return max(candidates)


def _detect_turnover_errors(body: str) -> List[str]:
    """全市场成交额误用 indices.amount_yi，或把主力净流入阈值当成成交额。"""
    errors: List[str] = []
    text = _normalize_turnover_text(body)

    for line_m in _RE_TURNOVER_FULL_MARKET.finditer(text):
        line = line_m.group(0)
        if _RE_MONEY_FLOW_CONTEXT.search(line):
            continue
        val = _turnover_amount_from_line(line)
        if val is not None and val < 500:
            errors.append(
                f"全市场成交额疑似错误（{val} 亿元）；须用 market_stats.total_amount"
                "（通常 1.5~5 万亿即 15000~50000 亿元），禁止用 indices.amount_yi"
            )
            return errors

    sec_m = _RE_SECTION_ONE.search(text)
    if sec_m:
        for line in sec_m.group(1).splitlines():
            if "成交额" not in line or _RE_MONEY_FLOW_CONTEXT.search(line):
                continue
            if re.search(r"(?:全市场|两市|总)成交额", line, re.I):
                continue
            val = _turnover_amount_from_line(line)
            if val is not None and val < 500:
                errors.append(
                    f"全市场成交额疑似错误（{val} 亿元）；须用 market_stats.total_amount"
                    "（通常 1.5~5 万亿即 15000~50000 亿元），禁止用 indices.amount_yi"
                )
                return errors

    return errors


def _has_three_scenarios(body: str) -> bool:
    """第四节：三种情景 + 概率 + 触发（不含应对/仓位要求）。"""
    text = body or ""
    if re.search(r"(?:3\s*种|三种|3个).*情景", text):
        return True
    if re.search(r"情景\s*[ABCabc]\s*[.\-–—]", text):
        return True
    scenario_rows = len(_RE_SCENARIO_ROW.findall(text))
    if scenario_rows >= 3 and re.search(r"\d+\s*%", text) and re.search(r"触发", text):
        return True
    sec_m = re.search(
        r"(?:###\s*)?四[、.][^\n]*(?:情景|预测|阶段)",
        text,
        re.I,
    )
    if sec_m:
        tail = text[sec_m.start() :]
        end_m = re.search(r"(?:###\s*)?五[、.]", tail)
        block = tail[: end_m.start()] if end_m else tail
        if len(_RE_SCENARIO_ROW.findall(block)) >= 3 and re.search(r"\d+\s*%", block):
            return re.search(r"触发", block) is not None
    return False


def _detect_market_only_stock_hints(body: str) -> List[str]:
    """极致复盘禁止变相荐股（价/只数/龙头示例）。"""
    errors: List[str] = []
    text = body or ""
    if re.search(
        r"价位在\s*\d+\.\d+|(?:低吸|买入).{0,12}\d+\s*[-~]\s*\d+\s*只|单只低吸",
        text,
    ):
        errors.append("极致复盘禁止具体价位/只数示例，决策只写板块级与信号阈值")
    if re.search(r"单票|单只(?:低吸|≤|<=)", text):
        errors.append("极致复盘禁止「单票/单只」仓位示例，决策只写板块级与信号阈值")
    if re.search(r"龙头.{0,4}如", text) or re.search(r"例如.{0,8}(?:电力|半导体)", text):
        errors.append("极致复盘禁止「龙头（如XX）」式点名，改用板块名")
    # 客观表可引用 board_ladder 名称；仅拦「N板（600519…）」或带买卖暗示的括号
    if re.search(
        r"\d+\s*板[（(][^）)]*(?:\d{6}|买入|低吸|关注|推荐|龙头)[^）)]*[）)]",
        text,
    ):
        errors.append(
            "极致复盘禁止连板高度括号内写个股代码或交易暗示，"
            "可写「4板（电力链，见 board_ladder）」或仅板块名"
        )
    return errors


def validate_assistant_market_output(
    content: str,
    *,
    message: str = "",
    expected_bar_date: str = "",
) -> PracticeValidationResult:
    """极致复盘 / 纯大盘：验五节结构、资金因果与指数准确性，不要求荐股。"""
    body = strip_assistant_qc_footer(content or "").strip()
    result = PracticeValidationResult(ok=True)
    if not body or body.startswith("⚠️"):
        result.ok = False
        result.errors.append("正文为空或为错误提示")
        return result

    expected = str(expected_bar_date or "").strip()[:10]
    if expected:
        m = _RE_MARKET_REVIEW_TITLE_DATE.search(body)
        if m:
            stated = f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
            if stated != expected:
                result.errors.append(
                    f"正文标题日期不一致：极致复盘写为 {stated}，"
                    f"应与行情基准日 {expected} 一致"
                )

    if len(body) < 900:
        result.errors.append(f"大盘分析过短（{len(body)} 字），八节大纲须写完整")

    if _looks_truncated_market_output(body):
        result.errors.append("输出疑似被截断（末尾不完整），须补全八节后再结束")

    if "资金轮动与跷跷板" not in body:
        result.errors.append("大盘分析缺少「资金轮动与跷跷板」")

    for err in _detect_index_price_errors(body):
        result.errors.append(err)
    for err in _detect_turnover_errors(body):
        result.errors.append(err)
    for err in _detect_market_only_stock_hints(body):
        result.errors.append(err)

    if not re.search(r"资金真实意图|真实意图[：:]", body):
        result.errors.append("第二节缺少「资金真实意图」判定（须二选一：防守/切换/诱多/布局/兑现 + 依据）")

    if not re.search(r"(?:五、|风险提示)", body, re.I):
        result.errors.append("缺少「五、风险提示」")
    if not re.search(r"(?:六、|外部观点对照|外部观点)", body, re.I):
        result.errors.append("缺少「六、外部观点对照」")
    if not re.search(r"(?:七、|总结)", body, re.I):
        result.errors.append("缺少「七、总结」")

    for pattern, err in _RE_MARKET_FORBIDDEN_PHRASES:
        if re.search(pattern, body, re.I):
            result.errors.append(err)

    if not re.search(r"主力", body):
        result.errors.append("第二节缺少「主力」行为分析")
    if not re.search(r"北向", body):
        result.errors.append("第二节缺少「北向」行为分析")

    causal_hits = len(_RE_CAUSAL_MARKERS.findall(body))
    if causal_hits < 4:
        result.errors.append(
            f"因果链不足：全文「因为/所以/导致/→」仅 {causal_hits} 处，要求 ≥4"
        )

    if not any(m in body for m in _MARKET_SECTION_MARKERS):
        result.errors.append("缺少「一、客观数据」等大盘章节标题")

    for pattern, err in _RE_MARKET_SECTION_CHECKS:
        if not re.search(pattern, body, re.I):
            result.errors.append(err)

    if not _has_three_scenarios(body):
        result.errors.append("第四节须写「三种情景」+ 概率 + 触发条件 + 市场含义")

    if not (_RE_SECTOR_NEWS.search(body) and _RE_SECTOR_FLOW.search(body) and _RE_SECTOR_CAUSAL.search(body)):
        result.errors.append(
            "第三节每板块须含【新闻驱动】【资金逻辑】【因果链】"
            "（或 **新闻驱动** / **资金逻辑** / **因果链**）"
        )

    msg = (message or "").strip()
    if re.search(r"外部观点|观点对照|search_market_review", msg, re.I):
        if not re.search(r"外部观点对照|外部观点|观点对照|search_market_review", body, re.I):
            result.errors.append(
                "缺少「六、外部观点对照」（须调用 search_market_review 并写异同或无结果说明）"
            )

    if "三、次日实战推荐" in body or _RE_RECO_TICKET.search(body):
        result.warnings.append("极致复盘不应含荐股段，请删除「三、次日实战推荐」及推荐票")

    if result.errors:
        result.ok = False
    return result
