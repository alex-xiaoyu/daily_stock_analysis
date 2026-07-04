# -*- coding: utf-8 -*-
"""
短线策略教训生成：验证昨日推荐表现 → LLM 结构化总结 → 写入 strategy_knowledge.json。

收盘后由 --short-term-review 自动触发，或手动 `python main.py --generate-lessons`。
"""

from __future__ import annotations

import json
import logging
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from data_provider.base import DataFetcherManager
from src.config import Config, get_config
from src.core.trading_calendar import (
    get_effective_trading_date,
    get_previous_trading_date,
)
from src.modules.knowledge_manager import KnowledgeManager
from src.services.daily_picks_regime import MarketRegime
from src.services.daily_picks_validation import validate_pick_outcome

logger = logging.getLogger(__name__)

_REPO = Path(__file__).resolve().parents[2]
_REPORTS = _REPO / "reports"
_DATA = _REPO / "data"

_BAR_DATE_RE = re.compile(r"技术面基准日[：:]\s*(\d{4}-\d{2}-\d{2})")
_REPORT_DATE_RE = re.compile(r"short_term_review_(\d{8})\.md$")
_RECO_ROW_RE = re.compile(
    r"^\|\s*\d+\s*\|\s*(\d{6})\s*\|\s*([^|]+)\|\s*[^|]+\|\s*([^|]+)\|\s*([^|]+)\|"
)


def _parse_date(s: str) -> Optional[date]:
    try:
        return datetime.strptime(s, "%Y-%m-%d").date()
    except ValueError:
        return None


def eval_date_for_signal_bar(bar_date: date) -> date:
    """信号基准日的下一 A 股交易日（验证日）。"""
    try:
        import exchange_calendars as xcals

        cal = xcals.get_calendar("XSHG")
        session = cal.date_to_session(bar_date, direction="previous")
        return cal.next_session(session).date()
    except Exception:
        d = bar_date + timedelta(days=1)
        while d.weekday() >= 5:
            d += timedelta(days=1)
        return d


def parse_bar_date_from_report(md_text: str) -> Optional[date]:
    m = _BAR_DATE_RE.search(md_text)
    if not m:
        return None
    return _parse_date(m.group(1))


def parse_report_date_from_path(path: Path) -> Optional[date]:
    m = _REPORT_DATE_RE.search(path.name)
    if not m:
        return None
    try:
        return datetime.strptime(m.group(1), "%Y%m%d").date()
    except ValueError:
        return None


def extract_short_term_reco_codes(md_text: str, *, max_codes: int = 10) -> List[str]:
    lines = md_text.splitlines()
    codes: List[str] = []
    in_section = False
    pat = re.compile(r"^\|\s*\d+\s*\|\s*(\d{6})\s*\|")

    for line in lines:
        if "明天" in line and "推荐" in line and "个股" in line:
            in_section = True
            continue
        if not in_section:
            continue
        s = line.strip()
        if not s.startswith("|"):
            if codes:
                break
            continue
        if s.startswith("| ---") or s.startswith("|---"):
            continue
        m = pat.match(s)
        if m:
            codes.append(m.group(1))
        if max_codes > 0 and len(codes) >= max_codes:
            break
    return codes


def extract_reco_rows(md_text: str, *, max_codes: int = 10) -> List[Dict[str, str]]:
    """解析推荐表：代码、名称、类型、打法。"""
    lines = md_text.splitlines()
    rows: List[Dict[str, str]] = []
    in_section = False
    for line in lines:
        if "明天" in line and "推荐" in line and "个股" in line:
            in_section = True
            continue
        if not in_section:
            continue
        s = line.strip()
        if not s.startswith("|"):
            if rows:
                break
            continue
        if s.startswith("| ---") or s.startswith("|---"):
            continue
        m = _RECO_ROW_RE.match(s)
        if m:
            rows.append(
                {
                    "code": m.group(1).strip(),
                    "name": m.group(2).strip(),
                    "stock_type": m.group(3).strip(),
                    "play_style": m.group(4).strip(),
                }
            )
        if max_codes > 0 and len(rows) >= max_codes:
            break
    return rows


def _dominant_play_style(rows: List[Dict[str, str]]) -> str:
    if not rows:
        return "综合"
    styles = [r.get("play_style") or "" for r in rows if r.get("play_style")]
    if not styles:
        return "综合"
    from collections import Counter

    return Counter(styles).most_common(1)[0][0]


def _parse_phase_from_report(md_text: str) -> str:
    m = re.search(r"情绪阶段[：:]\s*([^\n|*]+)", md_text)
    if m:
        return m.group(1).strip().strip("*")
    m2 = re.search(r"\*\*阶段[：:]\s*([^*]+)\*\*", md_text)
    if m2:
        return m2.group(1).strip()
    return ""


def _agg_win_rates(outcomes: List[Dict[str, Any]]) -> Tuple[Optional[float], Optional[float]]:
    ok = [r for r in outcomes if r.get("status") == "ok"]
    tradable = [r for r in ok if r.get("tradable")]
    close_wins = [r for r in ok if (r.get("close_chg_pct") or 0) > 0]
    day_wins = [r for r in tradable if (r.get("day_return_pct") or 0) > 0]
    close_wr = round(len(close_wins) / len(ok), 3) if ok else None
    disc_wr = round(len(day_wins) / len(tradable), 3) if tradable else None
    return close_wr, disc_wr


def validate_report_recommendations(
    report_path: Path,
    *,
    fetcher: Optional[DataFetcherManager] = None,
    allow_intraday: bool = False,
) -> Optional[Dict[str, Any]]:
    """
    对单份短线报告推荐做次日验证。

    返回 None：无推荐 / 验证日未收盘 / 无法解析基准日。
    """
    text = report_path.read_text(encoding="utf-8")
    codes = extract_short_term_reco_codes(text)
    if not codes:
        return None

    bar_d = parse_bar_date_from_report(text) or parse_report_date_from_path(report_path)
    if bar_d is None:
        return None

    eval_d = eval_date_for_signal_bar(bar_d)
    latest_closed = get_effective_trading_date("cn")
    if eval_d > latest_closed:
        return {
            "signal_date": bar_d.isoformat(),
            "eval_date": eval_d.isoformat(),
            "report_file": report_path.name,
            "pending": True,
            "pending_reason": f"验证日 {eval_d} 尚未收盘",
            "codes": codes,
            "reco_rows": extract_reco_rows(text),
            "outcomes": [],
            "close_win_rate": None,
            "discipline_win_rate": None,
        }

    fetcher = fetcher or DataFetcherManager()
    reco_rows = extract_reco_rows(text)
    by_code = {r["code"]: r for r in reco_rows}
    outcomes: List[Dict[str, Any]] = []
    for code in codes:
        meta = by_code.get(code) or {}
        outcomes.append(
            validate_pick_outcome(
                {
                    "code": code,
                    "name": meta.get("name") or code,
                    "track": "momentum",
                    "today_change_pct": 0.0,
                },
                target_trade_date=eval_d,
                ref_bar_date=bar_d,
                regime=MarketRegime.CONSOLIDATION,
                fetcher=fetcher,
                allow_intraday=allow_intraday,
            )
        )

    close_wr, disc_wr = _agg_win_rates(outcomes)
    phase = _parse_phase_from_report(text)
    stage_json = _load_emotion_phase(bar_d.isoformat())

    return {
        "signal_date": bar_d.isoformat(),
        "eval_date": eval_d.isoformat(),
        "report_date": (parse_report_date_from_path(report_path) or bar_d).isoformat(),
        "report_file": report_path.name,
        "pending": False,
        "codes": codes,
        "reco_rows": reco_rows,
        "play_style_dominant": _dominant_play_style(reco_rows),
        "stage_from_report": phase,
        "stage_from_json": stage_json,
        "outcomes": outcomes,
        "close_win_rate": close_wr,
        "discipline_win_rate": disc_wr,
    }


def _load_emotion_phase(bar_date: str) -> str:
    path = _DATA / "short_term_review" / f"{bar_date}.json"
    if not path.is_file():
        return ""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return ""
    em = (payload.get("emotion") or {})
    return str(em.get("phase_label") or em.get("phase") or "")


def _load_winrate_tail(n: int = 5) -> List[Dict[str, Any]]:
    path = _REPORTS / "winrate_compare.md"
    if not path.is_file():
        return []
    rows: List[Dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.startswith("| 202"):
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


def _lesson_prompt(payload: Dict[str, Any]) -> str:
    return f"""你是 A 股短线策略复盘官。根据下列**已验证**的推荐表现与情绪环境，输出一条可入库的结构化教训。

要求：
1. 只使用 JSON 中的数字与事实，禁止编造未给出的胜率或个股表现。
2. 若 pending=true 或 outcomes 为空，只输出简短说明「验证日未收盘，暂不生成规则」。
3. 否则必须输出**单行 JSON**（不要 markdown 代码块），字段：
   - stage: 情绪阶段（中文，如退潮/主升/高潮/冰点）
   - type: 打法类型（如接力/低吸/趋势，可与 play_style_dominant 一致）
   - lesson: 核心教训（≤120字）
   - suggestion: 明日/后续操作建议（≤120字）
   - rule: 可执行规则一句（如：高潮期接力票收盘胜率<45%时，推荐上限降至5只并优先低吸）

输入 JSON：
```json
{json.dumps(payload, ensure_ascii=False, indent=2)}
```
"""


def _parse_llm_lesson_json(text: str) -> Optional[Dict[str, str]]:
    if not text or not text.strip():
        return None
    raw = text.strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
    try:
        obj = json.loads(raw)
    except json.JSONDecodeError:
        m = re.search(r"\{[^{}]*\"lesson\"[^{}]*\}", raw, re.DOTALL)
        if not m:
            return None
        try:
            obj = json.loads(m.group(0))
        except json.JSONDecodeError:
            return None
    if not isinstance(obj, dict):
        return None
    return {
        "stage": str(obj.get("stage") or ""),
        "type": str(obj.get("type") or ""),
        "lesson": str(obj.get("lesson") or ""),
        "suggestion": str(obj.get("suggestion") or ""),
        "rule": str(obj.get("rule") or ""),
    }


def generate_lesson_from_validation(
    validation: Dict[str, Any],
    *,
    config: Optional[Config] = None,
    km: Optional[KnowledgeManager] = None,
    force: bool = False,
) -> Optional[Dict[str, Any]]:
    """对单次验证结果调用 LLM 并写入知识库。"""
    cfg = config or get_config()
    km = km or KnowledgeManager()

    signal_date = str(validation.get("signal_date") or "")
    eval_date = str(validation.get("eval_date") or "")
    report_file = str(validation.get("report_file") or "")

    if not signal_date:
        return None

    lesson_id = f"st:{signal_date}:{eval_date}"
    if force:
        data = km.load()
        lessons = [
            x
            for x in (data.get("lessons") or [])
            if not (
                str(x.get("date") or "") == signal_date
                and str(x.get("eval_date") or "") == eval_date
            )
        ]
        data["lessons"] = lessons
        km.save(data)
    elif km.find_lesson(
        signal_date=signal_date, eval_date=eval_date, report_file=report_file
    ):
        logger.info(
            "[StrategyLessons] 已存在教训 signal=%s eval=%s，跳过",
            signal_date,
            eval_date,
        )
        return km.find_lesson(
            signal_date=signal_date, eval_date=eval_date, report_file=report_file
        )

    if validation.get("pending"):
        logger.info(
            "[StrategyLessons] 验证日未收盘，跳过 LLM: %s",
            validation.get("pending_reason"),
        )
        return None

    outcomes = validation.get("outcomes") or []
    if not outcomes:
        return None

    enabled = getattr(cfg, "short_term_lessons_llm_enabled", True)
    if not enabled:
        stage = (
            validation.get("stage_from_report")
            or validation.get("stage_from_json")
            or "未知"
        )
        close_wr = validation.get("close_win_rate")
        wr_txt = f"{float(close_wr) * 100:.0f}%" if close_wr is not None else "—"
        return km.add_lesson(
            signal_date,
            stage,
            str(validation.get("play_style_dominant") or "综合"),
            validation.get("close_win_rate"),
            f"信号日 {signal_date} 推荐 {len(outcomes)} 只，验证日收盘胜率 {wr_txt}（未调 LLM）",
            "请开启 SHORT_TERM_LESSONS_LLM_ENABLED 生成详细教训",
            rule="",
            eval_date=eval_date,
            report_file=report_file,
            discipline_win_rate=validation.get("discipline_win_rate"),
            sources={"validation": validation},
            lesson_id=lesson_id,
        )

    payload = {
        "validation": {
            k: validation[k]
            for k in (
                "signal_date",
                "eval_date",
                "report_file",
                "close_win_rate",
                "discipline_win_rate",
                "play_style_dominant",
                "stage_from_report",
                "stage_from_json",
                "pending",
            )
            if k in validation
        },
        "per_stock": [
            {
                "code": o.get("code"),
                "name": o.get("name"),
                "close_chg_pct": o.get("close_chg_pct"),
                "day_return_pct": o.get("day_return_pct"),
                "tradable": o.get("tradable"),
                "status": o.get("status"),
            }
            for o in outcomes
            if isinstance(o, dict)
        ],
        "winrate_recent": _load_winrate_tail(),
    }

    try:
        from src.analyzer import GeminiAnalyzer

        analyzer = GeminiAnalyzer(config=cfg)
    except Exception as exc:
        logger.warning("[StrategyLessons] LLM 初始化失败: %s", exc)
        return None

    if not getattr(analyzer, "is_available", lambda: True)():
        logger.warning("[StrategyLessons] LLM 未配置，跳过教训生成")
        return None

    max_tokens = int(getattr(cfg, "short_term_lessons_max_tokens", 1200))
    temperature = float(getattr(cfg, "short_term_lessons_temperature", 0.3))

    try:
        raw = analyzer.generate_text(
            _lesson_prompt(payload),
            max_tokens=max_tokens,
            temperature=temperature,
        )
    except Exception as exc:
        logger.warning("[StrategyLessons] LLM 调用失败: %s", exc)
        return None

    parsed = _parse_llm_lesson_json(raw or "")
    if not parsed:
        logger.warning("[StrategyLessons] 无法解析 LLM JSON，保留原文摘要")
        parsed = {
            "stage": validation.get("stage_from_report")
            or validation.get("stage_from_json")
            or "未知",
            "type": str(validation.get("play_style_dominant") or "综合"),
            "lesson": (raw or "")[:200],
            "suggestion": "",
            "rule": "",
        }

    stage = parsed.get("stage") or validation.get("stage_from_report") or "未知"
    play = parsed.get("type") or validation.get("play_style_dominant") or "综合"

    return km.add_lesson(
        signal_date,
        stage,
        play,
        validation.get("close_win_rate"),
        parsed.get("lesson") or "",
        parsed.get("suggestion") or "",
        rule=parsed.get("rule") or "",
        eval_date=eval_date,
        report_file=report_file,
        discipline_win_rate=validation.get("discipline_win_rate"),
        sources={
            "validation_summary": {
                "n_codes": len(validation.get("codes") or []),
                "close_win_rate": validation.get("close_win_rate"),
                "discipline_win_rate": validation.get("discipline_win_rate"),
            },
            "report_file": report_file,
        },
        lesson_id=lesson_id,
    )


def generate_lesson_for_report(
    report_path: Path,
    *,
    config: Optional[Config] = None,
    force: bool = False,
) -> Optional[Dict[str, Any]]:
    validation = validate_report_recommendations(report_path)
    if validation is None:
        return None
    return generate_lesson_from_validation(
        validation, config=config, force=force
    )


def generate_pending_lessons(
    *,
    config: Optional[Config] = None,
    force: bool = False,
) -> List[Dict[str, Any]]:
    """扫描所有短线报告，为已收盘验证日补全教训。"""
    created: List[Dict[str, Any]] = []
    latest_closed = get_effective_trading_date("cn")

    for path in sorted(_REPORTS.glob("short_term_review_*.md")):
        validation = validate_report_recommendations(path)
        if validation is None or validation.get("pending"):
            continue
        eval_d = _parse_date(str(validation.get("eval_date") or ""))
        if eval_d is None or eval_d > latest_closed:
            continue
        entry = generate_lesson_from_validation(
            validation, config=config, force=force
        )
        if entry:
            created.append(entry)
    return created


def run_after_short_term_review(
    *,
    bar_date: str,
    report_path: Path,
    config: Optional[Config] = None,
) -> Optional[Dict[str, Any]]:
    """
    复盘结束后：优先为「刚可验证」的前一信号日写教训，再扫一遍 pending。
    """
    cfg = config or get_config()
    if not getattr(cfg, "short_term_auto_lessons", True):
        logger.info("[StrategyLessons] SHORT_TERM_AUTO_LESSONS=false，跳过")
        return None

    km = KnowledgeManager()
    created: List[Dict[str, Any]] = []

    # 1) 验证「上一交易日信号 → 当前 bar_date 表现」（昨日票池 + 今日涨跌）
    bar_d = _parse_date(bar_date)
    if bar_d:
        prev_signal = get_previous_trading_date("cn", before_date=bar_d)
        for path in sorted(_REPORTS.glob("short_term_review_*.md")):
            text = path.read_text(encoding="utf-8")
            sig = parse_bar_date_from_report(text)
            if sig != prev_signal:
                continue
            validation = validate_report_recommendations(path)
            if validation and not validation.get("pending"):
                entry = generate_lesson_from_validation(
                    validation, config=cfg, km=km
                )
                if entry:
                    created.append(entry)

    # 2) 补全其他已收盘未入库报告
    for entry in generate_pending_lessons(config=cfg, force=False):
        if entry.get("id") not in {c.get("id") for c in created}:
            created.append(entry)

    if created:
        logger.info("[StrategyLessons] 新增/更新教训 %s 条", len(created))
        return created[-1]
    return None


def run_generate_lessons_cli(
    *,
    bar_date: Optional[str] = None,
    config: Optional[Config] = None,
    force: bool = False,
) -> List[Dict[str, Any]]:
    """CLI：--generate-lessons。"""
    cfg = config or get_config()
    if bar_date:
        target: Optional[date] = _parse_date(bar_date)
        if target is None:
            raise ValueError(f"无效日期: {bar_date}")
        for path in sorted(_REPORTS.glob("short_term_review_*.md")):
            text = path.read_text(encoding="utf-8")
            if parse_bar_date_from_report(text) == target:
                entry = generate_lesson_for_report(
                    path, config=cfg, force=force
                )
                return [entry] if entry else []
        logger.warning("[StrategyLessons] 未找到基准日 %s 的报告", bar_date)
        return []

    return generate_pending_lessons(config=cfg, force=force)
