# -*- coding: utf-8 -*-
"""
跟踪池：每日跟踪 + 昨日复盘 + 个股长期档案。

与主分析 pipeline 互补，不替代深度 LLM 报告。
"""

from __future__ import annotations

import json
import logging
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

import pandas as pd

from data_provider.base import DataFetcherManager, normalize_stock_code
from src.config import Config, get_config
from src.core.trading_calendar import get_effective_trading_date, get_next_trading_date
from src.services.daily_picks_fetch import unwrap_daily_dataframe
from src.services.stock_memory_evaluation import (
    VERDICT_BASELINE,
    build_judgment_basis,
    collect_missing_data,
    evaluate_daily_prediction,
    get_global_judgment_rules,
)
from src.stock_analyzer import StockTrendAnalyzer
from src.storage import DatabaseManager
from src.utils.data_processing import extract_next_day_action

logger = logging.getLogger(__name__)

_CN_TZ = timezone(timedelta(hours=8))

TRACK_STATUS_WATCH = "watch"
TRACK_STATUS_HOLDING = "holding"
TRACK_STATUS_CLOSED = "closed"
ACTIVE_TRACK_STATUSES = frozenset({TRACK_STATUS_WATCH, TRACK_STATUS_HOLDING})

ENTRY_REASON_MIN_LEN = 15
ENTRY_REASON_MAX_LEN = 60
MANUAL_SOURCES = frozenset(
    {
        "manual",
        "manual_pick",
        "daily_picks_manual",
        "daily_picks_winrate_manual",
        "daily_picks_momentum_manual",
        "home_analysis_manual",
    }
)


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _data_dir() -> Path:
    d = _repo_root() / "data"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _track_pool_path() -> Path:
    return _data_dir() / "track_pool.json"


def _review_log_dir() -> Path:
    d = _data_dir() / "review_log"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _profiles_dir() -> Path:
    d = _data_dir() / "stock_profiles"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _prompt_path() -> Path:
    return _data_dir() / "prompts" / "stock_memory_prompt.txt"


def validate_entry_reason(
    reason: str,
    *,
    required: bool = True,
    source: str = "manual",
) -> Optional[str]:
    """校验入池理由；通过返回 None，失败返回错误文案。"""
    text = (reason or "").strip()
    if not text:
        if required and source in MANUAL_SOURCES:
            return "入池理由为必填（投研记录）"
        return None
    if len(text) < ENTRY_REASON_MIN_LEN:
        return f"入池理由建议不少于 {ENTRY_REASON_MIN_LEN} 字（当前 {len(text)} 字）"
    if len(text) > ENTRY_REASON_MAX_LEN:
        return f"入池理由不超过 {ENTRY_REASON_MAX_LEN} 字（当前 {len(text)} 字）"
    return None


def normalize_track_pool_item(item: Dict[str, Any]) -> Dict[str, Any]:
    """兼容旧字段并补齐 CRM 扩展字段。"""
    row = dict(item)
    if row.get("initial_notes") and not row.get("notes"):
        row["notes"] = str(row.pop("initial_notes", "") or "")
    row.setdefault("code", "")
    row.setdefault("name", row["code"])
    status = str(row.get("status") or TRACK_STATUS_WATCH).lower()
    if status not in (TRACK_STATUS_WATCH, TRACK_STATUS_HOLDING, TRACK_STATUS_CLOSED):
        status = TRACK_STATUS_WATCH
    row["status"] = status
    src = str(row.get("source") or "manual")
    if src.endswith("_momentum_momentum"):
        src = "daily_picks_momentum"
    row["source"] = src
    row.setdefault("entered_date", datetime.now(_CN_TZ).strftime("%Y-%m-%d"))
    row.setdefault("cost_price", None)
    row.setdefault("target_price", None)
    row.setdefault("stop_loss_price", None)
    if not row.get("entry_reason"):
        legacy = str(row.get("notes") or "").strip()
        row["entry_reason"] = legacy or "从选股自动加入，请在跟踪池管理页补充理由"
    row.setdefault("expected_period", "短线3-8天")
    row.setdefault("notes", "")
    row.setdefault("last_review_date", None)
    return row


def load_track_pool(*, persist_migration: bool = True) -> List[Dict[str, Any]]:
    path = _track_pool_path()
    if not path.exists():
        path.write_text("[]", encoding="utf-8")
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, list):
            return []
        pool = [normalize_track_pool_item(x) for x in raw if isinstance(x, dict)]
        if persist_migration and pool != raw:
            save_track_pool(pool)
        return pool
    except Exception as exc:
        logger.warning("[StockMemory] 读取跟踪池失败: %s", exc)
        return []


def save_track_pool(pool: List[Dict[str, Any]]) -> None:
    normalized = [normalize_track_pool_item(x) for x in pool]
    _track_pool_path().write_text(
        json.dumps(normalized, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def get_active_track_pool_codes() -> List[str]:
    """watch + holding 状态的代码列表（去重）。"""
    codes: List[str] = []
    seen = set()
    for item in load_track_pool(persist_migration=False):
        if str(item.get("status")) not in ACTIVE_TRACK_STATUSES:
            continue
        code = normalize_stock_code(str(item.get("code") or ""))
        if code and code not in seen:
            seen.add(code)
            codes.append(code)
    return codes


def build_auto_entry_reason(pick: Dict[str, Any], *, source: str) -> str:
    """Momentum 自动入池默认理由（15–60 字内）。"""
    score = pick.get("signal_score") or pick.get("composite_score")
    inflow = pick.get("inflow_5d")
    parts = ["Momentum表 Top"]
    if score is not None:
        parts.append(f"技术分{score}")
    if inflow is not None:
        try:
            parts.append(f"近5日主力{float(inflow):+.2f}")
        except (TypeError, ValueError):
            parts.append(f"近5日主力{inflow}")
    text = " + ".join(parts)
    if len(text) < ENTRY_REASON_MIN_LEN:
        text = (text + "；强势观察，待管理页补全目标价").strip()
    return text[:ENTRY_REASON_MAX_LEN]


def add_to_track_pool(
    code: str,
    name: str = "",
    *,
    source: str = "manual",
    status: str = TRACK_STATUS_WATCH,
    cost_price: Optional[float] = None,
    target_price: Optional[float] = None,
    stop_loss_price: Optional[float] = None,
    entry_reason: str = "",
    expected_period: str = "短线3-8天",
    notes: str = "",
    require_reason: Optional[bool] = None,
) -> bool:
    """加入跟踪池；已存在则跳过。返回是否新增。"""
    code = normalize_stock_code(code)
    if not code:
        return False

    src = (source or "manual").strip()
    must_reason = require_reason if require_reason is not None else src in MANUAL_SOURCES
    err = validate_entry_reason(entry_reason, required=must_reason, source=src)
    if err:
        raise ValueError(err)

    pool = load_track_pool()
    if any(str(item.get("code")) == code for item in pool):
        return False

    today = datetime.now(_CN_TZ).strftime("%Y-%m-%d")
    pool.append(
        normalize_track_pool_item(
            {
                "code": code,
                "name": name or code,
                "status": status,
                "source": src,
                "entered_date": today,
                "cost_price": cost_price,
                "target_price": target_price,
                "stop_loss_price": stop_loss_price,
                "entry_reason": (entry_reason or "").strip()
                or build_auto_entry_reason({"code": code}, source=src),
                "expected_period": expected_period or "短线3-8天",
                "notes": notes,
                "last_review_date": None,
            }
        )
    )
    save_track_pool(pool)
    logger.info("[StockMemory] 已加入跟踪池: %s %s | %s", code, name, entry_reason[:40])
    return True


def update_track_pool_item(
    code: str,
    *,
    patch: Dict[str, Any],
) -> bool:
    """按 code 更新跟踪池字段；不存在返回 False。"""
    code = normalize_stock_code(code)
    pool = load_track_pool()
    found = False
    for idx, item in enumerate(pool):
        if str(item.get("code")) != code:
            continue
        found = True
        merged = {**item, **patch, "code": code}
        if "entry_reason" in patch:
            err = validate_entry_reason(
                str(patch.get("entry_reason") or ""),
                required=True,
                source=str(merged.get("source") or "manual"),
            )
            if err:
                raise ValueError(err)
        if "status" in patch:
            st = str(patch["status"]).lower()
            if st not in (TRACK_STATUS_WATCH, TRACK_STATUS_HOLDING, TRACK_STATUS_CLOSED):
                raise ValueError(f"无效 status: {st}")
            merged["status"] = st
        pool[idx] = normalize_track_pool_item(merged)
        break
    if not found:
        return False
    save_track_pool(pool)
    return True


def remove_from_track_pool(code: str) -> bool:
    """从跟踪池移除标的；不存在返回 False。"""
    code = normalize_stock_code(code)
    if not code:
        return False
    pool = load_track_pool()
    filtered = [item for item in pool if str(item.get("code")) != code]
    if len(filtered) == len(pool):
        return False
    save_track_pool(filtered)
    logger.info("[StockMemory] 已从跟踪池移除: %s", code)
    return True


def add_picks_to_track_pool(
    picks: Sequence[Dict[str, Any]],
    *,
    source: str = "daily_picks_momentum",
    max_add: int = 2,
    auto_reason: bool = True,
) -> int:
    """批量入池（多用于 Momentum 自动入池）。返回新增数量。"""
    added = 0
    for item in list(picks)[: max(0, max_add)]:
        code = str(item.get("code") or "")
        name = str(item.get("name") or "")
        reason = str(item.get("entry_reason") or "").strip()
        if not reason and auto_reason:
            reason = build_auto_entry_reason(item, source=source)
        try:
            if add_to_track_pool(
                code,
                name,
                source=source,
                entry_reason=reason,
                require_reason=False,
            ):
                added += 1
        except ValueError as exc:
            logger.warning("[StockMemory] 跳过入池 %s: %s", code, exc)
    return added


def sync_track_pool_after_daily_picks(
    win_picks: Sequence[Dict[str, Any]],
    momentum_picks: Optional[Sequence[Dict[str, Any]]] = None,
    *,
    config: Optional[Config] = None,
) -> int:
    """每日选股落盘后自动入池：默认仅 Momentum Top 1–2，Winrate 默认 0。"""
    cfg = config or get_config()
    if not getattr(cfg, "stock_memory_auto_add_from_picks", True):
        return 0

    win_n = int(getattr(cfg, "stock_memory_winrate_add_n", 0))
    mom_n = int(getattr(cfg, "stock_memory_momentum_add_n", 2))
    win_slice = list(win_picks)[:win_n]
    mom_slice = list(momentum_picks or [])[:mom_n]

    added = 0
    if win_n > 0 and win_slice:
        added += add_picks_to_track_pool(
            win_slice,
            source="daily_picks_winrate",
            max_add=win_n,
        )
    if mom_n > 0 and mom_slice:
        added += add_picks_to_track_pool(
            mom_slice,
            source="daily_picks_momentum",
            max_add=mom_n,
        )
    return added


def sync_from_daily_picks_history(
    config: Optional[Config] = None,
) -> int:
    """从 daily_picks_history.json 最近一条记录自动入池。"""
    from src.services.daily_picks_history import load_history

    cfg = config or get_config()
    if not getattr(cfg, "stock_memory_auto_add_from_picks", True):
        return 0

    history = load_history()
    if not history:
        return 0
    last = history[-1]
    win_picks = list(last.get("picks") or [])
    mom_picks = list(last.get("momentum_picks") or [])
    if not mom_picks:
        mom_picks = [p for p in win_picks if p.get("track") == "momentum"]
        win_picks = [p for p in win_picks if p.get("track") != "momentum"]
    return sync_track_pool_after_daily_picks(win_picks, mom_picks, config=cfg)


def _load_prompt_template() -> str:
    path = _prompt_path()
    if path.exists():
        return path.read_text(encoding="utf-8")
    return "请根据客观事实输出跟踪复盘报告。"


def _parse_raw_result(raw: Optional[str]) -> Optional[Dict[str, Any]]:
    if not raw:
        return None
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _yesterday_analysis_record(
    code: str,
    *,
    before_date: Optional[date] = None,
) -> Optional[Any]:
    """取上一交易日（相对 effective bar）之前最近一条分析记录。"""
    db = DatabaseManager.get_instance()
    records = db.get_analysis_history(code=code, days=60, limit=30)
    if not records:
        return None

    bar = before_date or get_effective_trading_date("cn")
    candidates = []
    for rec in records:
        created = rec.created_at
        if created is None:
            continue
        rec_date = created.date() if hasattr(created, "date") else bar
        if rec_date < bar:
            candidates.append(rec)
    if not candidates:
        return records[0] if records else None
    return candidates[0]


def _daily_pct_from_df(df: Optional[pd.DataFrame]) -> Optional[float]:
    if df is None or df.empty or len(df) < 2:
        return None
    work = df.sort_values("date")
    close = pd.to_numeric(work["close"], errors="coerce")
    if len(close) < 2:
        return None
    prev_c = float(close.iloc[-2])
    last_c = float(close.iloc[-1])
    if prev_c <= 0:
        return None
    return (last_c - prev_c) / prev_c * 100.0


def _build_trend_summary(df: Optional[pd.DataFrame], code: str) -> Dict[str, Any]:
    if df is None or df.empty:
        return {}
    try:
        result = StockTrendAnalyzer().analyze(df, code)
        return {
            "trend_status": result.trend_status.value,
            "bias_ma5": round(float(result.bias_ma5), 2),
            "volume_ratio_5d": round(float(result.volume_ratio_5d), 2),
            "buy_signal": result.buy_signal.value,
            "signal_score": int(result.signal_score),
        }
    except Exception as exc:
        logger.debug("[StockMemory] 趋势分析失败 %s: %s", code, exc)
        return {}


def build_stock_facts(
    item: Dict[str, Any],
    *,
    fetcher: Optional[DataFetcherManager] = None,
    band_pct: float = 1.5,
) -> Dict[str, Any]:
    """拉取行情并生成供 LLM / 落盘用的客观事实。"""
    fetcher = fetcher or DataFetcherManager()
    code = normalize_stock_code(str(item.get("code") or ""))
    name = str(item.get("name") or code)
    bar_date = get_effective_trading_date("cn")

    raw = fetcher.get_daily_data(code, days=90)
    df = unwrap_daily_dataframe(raw)
    today_pct = _daily_pct_from_df(df)
    trend = _build_trend_summary(df, code)

    prev_rec = _yesterday_analysis_record(code, before_date=bar_date)
    next_action = None
    sentiment = None
    op_advice = None
    trend_pred = None
    news_snippet = None

    if prev_rec is not None:
        raw_payload = _parse_raw_result(prev_rec.raw_result)
        next_action = extract_next_day_action(raw_payload or {})
        sentiment = prev_rec.sentiment_score
        op_advice = prev_rec.operation_advice
        trend_pred = prev_rec.trend_prediction
        if prev_rec.news_content:
            news_snippet = str(prev_rec.news_content)[:500]

    eval_result = evaluate_daily_prediction(
        next_day_action=next_action,
        operation_advice=op_advice,
        trend_prediction=trend_pred,
        today_pct=today_pct,
        band_pct=band_pct,
    )

    profile = load_stock_profile(code)
    lessons = profile.get("recent_lessons") or []

    facts = {
        "code": code,
        "name": name,
        "status": item.get("status", "watch"),
        "source": item.get("source", ""),
        "cost_price": item.get("cost_price"),
        "bar_date": bar_date.isoformat(),
        "target_trade_date": get_next_trading_date("cn").isoformat(),
        "today_pct": today_pct,
        "trend": trend,
        "yesterday_next_day_action": next_action,
        "yesterday_sentiment_score": sentiment,
        "yesterday_operation_advice": op_advice,
        "yesterday_trend_prediction": trend_pred,
        "news_snippet": news_snippet,
        "system_verdict": eval_result.get("verdict"),
        "system_verdict_label": eval_result.get("verdict_label"),
        "system_direction_expected": eval_result.get("direction_expected"),
        "direction_correct": eval_result.get("direction_correct"),
        "profile_lessons": lessons[-3:],
    }
    return augment_facts_for_ui(facts, eval_result)


def augment_facts_for_ui(
    facts: Dict[str, Any],
    eval_result: Dict[str, Any],
) -> Dict[str, Any]:
    """补充 UI 所需的缺失项与判断依据。"""
    enriched = dict(facts)
    enriched["evaluation"] = dict(eval_result)
    enriched["missing_data"] = collect_missing_data(
        next_day_action=facts.get("yesterday_next_day_action"),
        operation_advice=facts.get("yesterday_operation_advice"),
        trend_prediction=facts.get("yesterday_trend_prediction"),
        today_pct=facts.get("today_pct"),
        trend=facts.get("trend") or {},
        sentiment=facts.get("yesterday_sentiment_score"),
        verdict=eval_result.get("verdict"),
    )
    enriched["judgment_basis"] = build_judgment_basis(
        eval_result,
        bar_date=str(facts.get("bar_date") or ""),
    )
    return enriched


def load_latest_review_log() -> Optional[Dict[str, Any]]:
    """读取最近一份 review_log JSON。"""
    log_dir = _review_log_dir()
    if not log_dir.is_dir():
        return None
    files = sorted(log_dir.glob("*.json"), reverse=True)
    if not files:
        return None
    try:
        data = json.loads(files[0].read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception as exc:
        logger.warning("[StockMemory] 读取 review_log 失败: %s", exc)
        return None


def _summarize_verdicts(items: List[Dict[str, Any]]) -> Dict[str, int]:
    counts = {
        "correct": 0,
        "partial": 0,
        "wrong": 0,
        "false_negative": 0,
        "false_positive": 0,
        "baseline": 0,
        "unknown": 0,
        "pending": 0,
    }
    for row in items:
        facts = row.get("facts") or {}
        verdict = str(facts.get("system_verdict") or "pending")
        if verdict not in counts:
            counts["pending"] += 1
        else:
            counts[verdict] += 1
    return counts


def build_review_dashboard(
    config: Optional[Config] = None,
    *,
    live: bool = False,
    fetcher: Optional[DataFetcherManager] = None,
) -> Dict[str, Any]:
    """构建跟踪复盘可视化数据（优先 review_log，可选 live 刷新）。"""
    cfg = config or get_config()
    band = float(getattr(cfg, "stock_memory_review_band_pct", 1.5))
    pool = [
        p
        for p in load_track_pool()
        if str(p.get("status", TRACK_STATUS_WATCH)) in ACTIVE_TRACK_STATUSES
    ]

    log = load_latest_review_log()
    log_by_code: Dict[str, Dict[str, Any]] = {}
    review_date = None
    target_trade_date = None
    if log:
        review_date = log.get("date")
        target_trade_date = log.get("target_trade_date")
        for item in log.get("items") or []:
            if isinstance(item, dict) and item.get("code"):
                log_by_code[str(item["code"])] = item

    fetcher = fetcher or DataFetcherManager()
    cards: List[Dict[str, Any]] = []

    for item in pool:
        code = str(item.get("code") or "")
        cached = log_by_code.get(code)
        facts: Optional[Dict[str, Any]] = None
        report_excerpt = None
        review_status = "not_reviewed"

        if cached and isinstance(cached.get("facts"), dict) and not live:
            facts = dict(cached["facts"])
            report_excerpt = cached.get("report_excerpt")
            review_status = "from_log"
        elif live:
            try:
                facts = build_stock_facts(item, fetcher=fetcher, band_pct=band)
                review_status = "live"
            except Exception as exc:
                facts = {
                    "code": code,
                    "name": item.get("name", code),
                    "missing_data": [
                        {"key": "error", "label": "拉取失败", "detail": str(exc)},
                    ],
                    "judgment_basis": [],
                    "system_verdict": None,
                    "system_verdict_label": "未复盘",
                }
                review_status = "error"
        else:
            facts = {
                "code": code,
                "name": item.get("name", code),
                "status": item.get("status"),
                "missing_data": [
                    {
                        "key": "review",
                        "label": "日复盘",
                        "detail": "尚未运行日复盘；请点击「运行日复盘」生成数据",
                    }
                ],
                "judgment_basis": [],
                "system_verdict": None,
                "system_verdict_label": "待复盘",
            }

        if facts and "missing_data" not in facts:
            eval_stub = facts.get("evaluation") or {
                "verdict": facts.get("system_verdict"),
                "verdict_label": facts.get("system_verdict_label"),
                "direction_expected": facts.get("system_direction_expected"),
                "direction_correct": facts.get("direction_correct"),
                "today_pct": facts.get("today_pct"),
                "band_pct": band,
                "prediction_text": " ".join(
                    p
                    for p in (
                        str(facts.get("yesterday_next_day_action") or ""),
                        str(facts.get("yesterday_operation_advice") or ""),
                        str(facts.get("yesterday_trend_prediction") or ""),
                    )
                    if p
                ).strip(),
            }
            facts = augment_facts_for_ui(facts, eval_stub)

        cards.append(
            {
                "code": code,
                "name": (facts or {}).get("name") or item.get("name"),
                "pool": {
                    "status": item.get("status"),
                    "source": item.get("source"),
                    "entry_reason": item.get("entry_reason"),
                    "last_review_date": item.get("last_review_date"),
                },
                "facts": facts,
                "report_excerpt": report_excerpt,
                "review_status": review_status,
            }
        )

    return {
        "review_date": review_date,
        "target_trade_date": target_trade_date,
        "band_pct": band,
        "judgment_rules": get_global_judgment_rules(band),
        "summary": _summarize_verdicts(cards),
        "pool_count": len(pool),
        "items": cards,
        "has_review_log": log is not None,
        "live": live,
    }


def format_fallback_section(facts: Dict[str, Any]) -> str:
    """LLM 不可用时的结构化文本。"""
    code = facts.get("code", "")
    name = facts.get("name", "")
    lines = [
        f"【{code} {name}】",
        f"当前状态：{facts.get('status', 'watch')}",
        "",
        "【昨日预测】",
        str(facts.get("yesterday_next_day_action") or "无/首日"),
        "",
        "【今日实际走势】",
        f"涨跌幅: {facts.get('today_pct')}% ；趋势: {facts.get('trend')}",
        "",
        "【预测准确性】",
        str(facts.get("system_verdict_label") or "未知"),
        "",
        "【机器判定】",
        f"verdict={facts.get('system_verdict')} direction={facts.get('system_direction_expected')}",
    ]
    return "\n".join(lines)


def load_stock_profile(code: str) -> Dict[str, Any]:
    code = normalize_stock_code(code)
    path = _profiles_dir() / f"{code}.json"
    if not path.exists():
        return {
            "code": code,
            "episodes": [],
            "stats": {
                "total_reviews": 0,
                "correct": 0,
                "partial": 0,
                "wrong": 0,
                "false_negative": 0,
            },
            "memory": {
                "fit_scenarios": [],
                "risk_scenarios": [],
                "preferred_entry_type": "",
            },
            "recent_lessons": [],
        }
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {"code": code, "episodes": [], "stats": {}, "memory": {}, "recent_lessons": []}


def save_stock_profile(code: str, profile: Dict[str, Any]) -> None:
    code = normalize_stock_code(code)
    path = _profiles_dir() / f"{code}.json"
    path.write_text(json.dumps(profile, ensure_ascii=False, indent=2), encoding="utf-8")


def update_stock_profile_from_facts(
    code: str,
    facts: Dict[str, Any],
    *,
    llm_section: str = "",
) -> None:
    profile = load_stock_profile(code)
    stats = profile.setdefault(
        "stats",
        {"total_reviews": 0, "correct": 0, "partial": 0, "wrong": 0, "false_negative": 0},
    )
    verdict = str(facts.get("system_verdict") or "")
    stats["total_reviews"] = int(stats.get("total_reviews", 0)) + 1
    if verdict == "correct":
        stats["correct"] = int(stats.get("correct", 0)) + 1
    elif verdict == "partial":
        stats["partial"] = int(stats.get("partial", 0)) + 1
    elif verdict == "false_negative":
        stats["false_negative"] = int(stats.get("false_negative", 0)) + 1
        stats["wrong"] = int(stats.get("wrong", 0)) + 1
    elif verdict in ("wrong", "false_positive"):
        stats["wrong"] = int(stats.get("wrong", 0)) + 1

    episode = {
        "date": datetime.now(_CN_TZ).strftime("%Y-%m-%d"),
        "today_pct": facts.get("today_pct"),
        "verdict": verdict,
        "verdict_label": facts.get("system_verdict_label"),
        "direction_expected": facts.get("system_direction_expected"),
    }
    episodes = profile.setdefault("episodes", [])
    episodes.append(episode)
    if len(episodes) > 60:
        profile["episodes"] = episodes[-60:]

    lessons = profile.setdefault("recent_lessons", [])
    if verdict not in (VERDICT_BASELINE, "correct") and llm_section:
        snippet = llm_section[:200].replace("\n", " ")
        if snippet:
            lessons.append(f"{episode['date']}: {snippet}")
    if len(lessons) > 15:
        profile["recent_lessons"] = lessons[-15:]

    save_stock_profile(code, profile)


def _generate_llm_section(
    facts: Dict[str, Any],
    *,
    analyzer: Any = None,
    config: Optional[Config] = None,
) -> str:
    cfg = config or get_config()
    if not getattr(cfg, "stock_memory_use_llm", True):
        return format_fallback_section(facts)

    if analyzer is None:
        try:
            from src.analyzer import GeminiAnalyzer

            analyzer = GeminiAnalyzer()
        except Exception as exc:
            logger.warning("[StockMemory] LLM 不可用: %s", exc)
            return format_fallback_section(facts)

    prompt = _load_prompt_template()
    payload = json.dumps(facts, ensure_ascii=False, indent=2)
    full_prompt = f"{prompt}\n{payload}"

    try:
        text = analyzer.generate_text(full_prompt, max_tokens=1800, temperature=0.25)
        if text and text.strip():
            return text.strip()
    except Exception as exc:
        logger.warning("[StockMemory] LLM 生成失败: %s", exc)
    return format_fallback_section(facts)


def daily_run(
    config: Optional[Config] = None,
    *,
    analyzer: Any = None,
    fetcher: Optional[DataFetcherManager] = None,
) -> Path:
    """
    跟踪池每日主流程：逐只构建事实 → LLM/兜底报告 → review_log + 档案 + 汇总 Markdown。
    """
    cfg = config or get_config()
    fetcher = fetcher or DataFetcherManager()
    band = float(getattr(cfg, "stock_memory_review_band_pct", 1.5))

    pool = [
        p for p in load_track_pool()
        if str(p.get("status", TRACK_STATUS_WATCH)) in ACTIVE_TRACK_STATUSES
    ]
    today = datetime.now(_CN_TZ).strftime("%Y-%m-%d")
    target_date = get_next_trading_date("cn").strftime("%Y-%m-%d")

    logger.info("[StockMemory] 开始每日跟踪，共 %d 只", len(pool))

    sections: List[str] = []
    review_items: List[Dict[str, Any]] = []

    header = [
        f"# 跟踪池日报（面向 {target_date}）",
        "",
        f"> 生成时间：{datetime.now(_CN_TZ).strftime('%Y-%m-%d %H:%M')}  |  "
        f"技术面基准日：{get_effective_trading_date('cn')}",
        "",
    ]
    sections.extend(header)

    if not pool:
        sections.append("跟踪池为空。可从每日选股自动入池或调用 `add_to_track_pool`。")
    else:
        for item in pool:
            code = str(item.get("code", ""))
            logger.info("[StockMemory] 分析 %s", code)
            try:
                facts = build_stock_facts(item, fetcher=fetcher, band_pct=band)
                section = _generate_llm_section(facts, analyzer=analyzer, config=cfg)
                update_stock_profile_from_facts(code, facts, llm_section=section)
                update_track_pool_item(code, patch={"last_review_date": today})
                review_items.append(
                    {
                        "code": code,
                        "name": facts.get("name"),
                        "facts": facts,
                        "report_excerpt": section[:800],
                    }
                )
                sections.append(section)
                sections.append("")
                sections.append("---")
                sections.append("")
            except Exception as exc:
                logger.error("[StockMemory] %s 失败: %s", code, exc)
                sections.append(f"【{code}】分析失败: {exc}")
                sections.append("")

    review_path = _review_log_dir() / f"{today}.json"
    review_path.write_text(
        json.dumps(
            {"date": today, "target_trade_date": target_date, "items": review_items},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    reports_dir = _repo_root() / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    out_path = reports_dir / f"stock_memory_{today.replace('-', '')}.md"
    out_path.write_text("\n".join(sections), encoding="utf-8")
    logger.info("[StockMemory] 已保存 %s", out_path)
    return out_path


class StockMemoryAgent:
    """薄封装，兼容对话中的类名用法。"""

    def __init__(self, config: Optional[Config] = None) -> None:
        self.config = config or get_config()

    def load_track_pool(self) -> List[Dict[str, Any]]:
        return load_track_pool()

    def save_track_pool(self, pool: List[Dict[str, Any]]) -> None:
        save_track_pool(pool)

    def add_to_track_pool(
        self,
        code: str,
        name: str,
        source: str = "manual",
    ) -> bool:
        return add_to_track_pool(code, name, source=source)

    def daily_run(self, *, analyzer: Any = None) -> Path:
        return daily_run(self.config, analyzer=analyzer)
