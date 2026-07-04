# -*- coding: utf-8 -*-
"""
规则选股（无 LLM）：全市场 spot + a-stock-data 补字段 → 硬规则筛选 → 报告。

独立链路，不修改 daily_picks / short_term_review。
"""

from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import pandas as pd

from data_provider.base import is_bse_code, is_st_stock, normalize_stock_code
from data_provider.data_fetcher import get_a_stock_data_client

logger = logging.getLogger(__name__)

_CN_TZ = timezone.utc  # report timestamps use local iso via datetime.now without tz is ok - use +08 in script

RULE_SPECS: Tuple[Tuple[str, str], ...] = (
    ("r1_not_st", "非 ST/*ST"),
    ("r2_board", "沪深主板/创业板（不含科创/北交）"),
    ("r3_float_mcap", "流通市值 30–1800 亿元"),
    ("r4_amount", "成交额 ≥ 1 亿元"),
    ("r5_turnover", "换手率 1%–20%"),
    ("r6_vol_ratio", "量比 ≥ 1.2"),
    ("r11_day_change", "日涨跌幅 -3% ~ +9%（过滤放量大跌与涨停追高）"),
    ("r7_main_inflow_5d", "近 5 日主力净流入合计 ≥ 0.5 亿元"),
    ("r8_gain_20d", "近 20 日涨幅 0%–50%"),
    ("r9_ma_bull", "MA5 > MA20（多头排列）"),
    ("r10_above_ma5", "收盘价 > MA5（站上短期均线）"),
)


@dataclass
class StockScreenConfig:
    bar_date: str
    float_mcap_min_yi: float = 30.0
    float_mcap_max_yi: float = 1800.0
    min_amount_yi: float = 1.0
    turnover_min_pct: float = 1.0
    turnover_max_pct: float = 20.0
    min_vol_ratio: float = 1.2
    min_day_change_pct: float = -3.0
    max_day_change_pct: float = 9.0
    min_main_inflow_5d_yi: float = 0.5
    min_gain_20d_pct: float = 0.0
    max_gain_20d_pct: float = 50.0
    max_enrich: int = 250
    tencent_batch_size: int = 80
    tencent_sleep_s: float = 0.08
    enrich_sleep_s: float = 0.12
    daily_tail_n: int = 5
    report_top_n: int = 80


@dataclass
class RuleResult:
    rule_id: str
    label: str
    passed: bool
    actual: Any = None
    threshold: str = ""
    note: str = ""


@dataclass
class ScreenedStock:
    code: str
    name: str
    price: Optional[float] = None
    change_pct: Optional[float] = None
    float_mcap_yi: Optional[float] = None
    vol_ratio: Optional[float] = None
    turnover_pct: Optional[float] = None
    amount_yi: Optional[float] = None
    main_inflow_5d_yi: Optional[float] = None
    gain_20d_pct: Optional[float] = None
    ma5: Optional[float] = None
    ma20: Optional[float] = None
    rules: List[RuleResult] = field(default_factory=list)
    daily_tail: List[Dict[str, Any]] = field(default_factory=list)
    all_passed: bool = False

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["rules"] = [asdict(r) for r in self.rules]
        return d


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _screen_data_dir() -> Path:
    d = _repo_root() / "data" / "stock_screen"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _norm_bar_date(bar_date: str) -> str:
    s = str(bar_date or "").strip()[:10]
    if len(s) == 8 and s.isdigit():
        return f"{s[:4]}-{s[4:6]}-{s[6:8]}"
    return s


def _is_main_cyb_code(code: str) -> bool:
    c = normalize_stock_code(code)
    if not c or len(c) != 6 or is_bse_code(c):
        return False
    if c.startswith("688"):
        return False
    return c.startswith(("60", "00", "30"))


def _safe_float(val: Any, default: Optional[float] = None) -> Optional[float]:
    try:
        if val is None or (isinstance(val, float) and pd.isna(val)):
            return default
        return float(val)
    except (TypeError, ValueError):
        return default


def load_spot_universe(bar_date: str) -> pd.DataFrame:
    from src.services.short_term_market_cache import load_spot_market

    bd = _norm_bar_date(bar_date)
    df = load_spot_market(bd)
    if df is None or df.empty:
        raise FileNotFoundError(
            f"缺少全市场现货：请先运行 "
            f"python main.py --short-term-fetch-market --short-term-date {bd}"
        )
    col_map = {
        "code": "代码",
        "name": "名称",
        "change_pct": "涨跌幅",
        "amount": "成交额",
        "turnover": "换手率",
    }
    for src, dst in col_map.items():
        if src in df.columns and dst not in df.columns:
            df = df.rename(columns={src: dst})
    if "代码" not in df.columns:
        raise ValueError("spot 缺少代码列")
    df["代码"] = df["代码"].astype(str).map(normalize_stock_code)
    return df


def _spot_amount_yi(row: pd.Series) -> Optional[float]:
    amt = row.get("成交额")
    v = _safe_float(amt)
    if v is None:
        return None
    # spot 成交额多为元
    if v > 1e6:
        return round(v / 1e8, 2)
    if v > 1000:
        return round(v / 1e4, 2)
    return round(v, 2)


def _day_change_ok(change_pct: Optional[float], cfg: StockScreenConfig) -> bool:
    return (
        change_pct is not None
        and cfg.min_day_change_pct <= change_pct <= cfg.max_day_change_pct
    )


def _evaluate_spot_rules(
    code: str,
    name: str,
    *,
    turnover_pct: Optional[float],
    amount_yi: Optional[float],
    change_pct: Optional[float] = None,
    cfg: StockScreenConfig,
) -> List[RuleResult]:
    results: List[RuleResult] = []
    results.append(
        RuleResult(
            "r1_not_st",
            "非 ST/*ST",
            not is_st_stock(name),
            actual=name,
            threshold="名称不含 ST",
        )
    )
    results.append(
        RuleResult(
            "r2_board",
            "沪深主板/创业板",
            _is_main_cyb_code(code),
            actual=code,
            threshold="60/00/30 开头，非 688/北交",
        )
    )
    results.append(
        RuleResult(
            "r4_amount",
            "成交额",
            amount_yi is not None and amount_yi >= cfg.min_amount_yi,
            actual=amount_yi,
            threshold=f"≥ {cfg.min_amount_yi} 亿",
        )
    )
    t_ok = (
        turnover_pct is not None
        and cfg.turnover_min_pct <= turnover_pct <= cfg.turnover_max_pct
    )
    results.append(
        RuleResult(
            "r5_turnover",
            "换手率",
            t_ok,
            actual=turnover_pct,
            threshold=f"{cfg.turnover_min_pct}%–{cfg.turnover_max_pct}%",
        )
    )
    results.append(
        RuleResult(
            "r11_day_change",
            "日涨跌幅",
            _day_change_ok(change_pct, cfg),
            actual=change_pct if change_pct is not None else "数据缺失",
            threshold=f"{cfg.min_day_change_pct}%–{cfg.max_day_change_pct}%",
            note="" if change_pct is not None else "spot 缺涨跌幅",
        )
    )
    return results


def _evaluate_quote_rules(
    q: Dict[str, Any],
    cfg: StockScreenConfig,
) -> List[RuleResult]:
    fmc = _safe_float(q.get("float_mcap_yi"))
    vr = _safe_float(q.get("vol_ratio"))
    tr = _safe_float(q.get("turnover_pct"))
    amt_wan = _safe_float(q.get("amount_wan"))
    amt_yi = round(amt_wan / 10000, 2) if amt_wan else None
    mcap_ok = (
        fmc is not None
        and cfg.float_mcap_min_yi <= fmc <= cfg.float_mcap_max_yi
    )
    out = [
        RuleResult(
            "r3_float_mcap",
            "流通市值",
            mcap_ok,
            actual=fmc,
            threshold=f"{cfg.float_mcap_min_yi}–{cfg.float_mcap_max_yi} 亿",
        ),
        RuleResult(
            "r6_vol_ratio",
            "量比",
            vr is not None and vr >= cfg.min_vol_ratio,
            actual=vr,
            threshold=f"≥ {cfg.min_vol_ratio}",
        ),
    ]
    if tr is not None:
        out.append(
            RuleResult(
                "r5_turnover",
                "换手率(腾讯)",
                cfg.turnover_min_pct <= tr <= cfg.turnover_max_pct,
                actual=tr,
                threshold=f"{cfg.turnover_min_pct}%–{cfg.turnover_max_pct}%",
                note="覆盖 spot 换手",
            )
        )
    if amt_yi is not None:
        out.append(
            RuleResult(
                "r4_amount",
                "成交额(腾讯)",
                amt_yi >= cfg.min_amount_yi,
                actual=amt_yi,
                threshold=f"≥ {cfg.min_amount_yi} 亿",
                note="覆盖 spot 成交额",
            )
        )
    return out


def _sum_main_inflow_5d(rows: List[Dict[str, Any]]) -> Optional[float]:
    """东财日资金流 main_net 单位为元，汇总最近 5 个交易日。"""
    if not rows:
        return None
    tail = rows[-5:]
    try:
        total = sum(float(r.get("main_net") or 0) for r in tail)
    except (TypeError, ValueError):
        return None
    return round(total / 1e8, 2)


def _fetch_main_inflow_5d_yi(code: str) -> Tuple[Optional[float], str]:
    """5 日主力净流入（亿元），多源 fallback。"""
    client = get_a_stock_data_client()
    try:
        rows = client.get_stock_fund_flow_120d(code)
        v = _sum_main_inflow_5d(rows)
        if v is not None:
            return v, "a_stock_em_daykline"
    except Exception as exc:
        logger.debug("[StockScreen] em fund_flow %s: %s", code, exc)

    try:
        from data_provider.tushare_moneyflow import fetch_moneyflow_summary

        mf = fetch_moneyflow_summary(code, days=30)
        raw = mf.get("inflow_5d")
        if raw is not None:
            # Tushare moneyflow 金额为万元
            return round(float(raw) / 10000.0, 2), str(mf.get("source") or "tushare")
    except Exception as exc:
        logger.debug("[StockScreen] tushare moneyflow %s: %s", code, exc)

    try:
        from data_provider.adata_bridge import fetch_capital_flow_df, parse_capital_flow_summary

        df = fetch_capital_flow_df(code)
        if df is not None and not df.empty:
            summary = parse_capital_flow_summary(df)
            raw = summary.get("inflow_5d")
            if raw is not None:
                # adata 通常为元
                return round(float(raw) / 1e8, 2), "adata"
    except Exception as exc:
        logger.debug("[StockScreen] adata fund_flow %s: %s", code, exc)

    try:
        from src.config import get_config
        from src.services.short_term_scoring import _fetch_capital_flow_for_short_term

        cf = _fetch_capital_flow_for_short_term(code, config=get_config())
        raw = cf.get("inflow_5d") or cf.get("main_net_inflow")
        if raw is not None:
            val = float(raw)
            if abs(val) > 1e6:
                return round(val / 1e8, 2), str(cf.get("source") or "short_term_cf")
            if abs(val) > 500:
                return round(val / 10000.0, 2), str(cf.get("source") or "short_term_cf_wan")
            return round(val, 2), str(cf.get("source") or "short_term_cf")
    except Exception as exc:
        logger.debug("[StockScreen] short_term cf %s: %s", code, exc)

    return None, ""


def _norm_kline_date(raw: Any) -> str:
    s = str(raw or "").strip()
    if len(s) >= 10 and s[4] == "-":
        return s[:10]
    digits = "".join(ch for ch in s if ch.isdigit())
    if len(digits) >= 8:
        return f"{digits[:4]}-{digits[4:6]}-{digits[6:8]}"
    return ""


def _ma_from_closes(closes: Sequence[float], n: int) -> Optional[float]:
    if len(closes) < n:
        return None
    return round(sum(closes[-n:]) / n, 2)


def _kline_as_of_bar_date(kline: Dict[str, Any], bar_date: str) -> Dict[str, Any]:
    """将 K 线截止至 bar_date（含），并重算 MA/收盘，避免报告日混入下一交易日。"""
    bd = _norm_bar_date(bar_date)
    tail = list(kline.get("daily_tail") or [])
    kept: List[Dict[str, Any]] = []
    for row in tail:
        d = _norm_kline_date(row.get("date"))
        if d and d <= bd:
            kept.append(dict(row))
    if not kept:
        return kline
    closes: List[float] = []
    for row in kept:
        c = _safe_float(row.get("close"))
        if c and c > 0:
            closes.append(c)
    out = dict(kline)
    out["daily_tail"] = kept
    if closes:
        out["close"] = closes[-1]
        ma5 = _ma_from_closes(closes, 5)
        ma20 = _ma_from_closes(closes, 20)
        if ma5 is not None:
            out["ma5"] = ma5
        if ma20 is not None:
            out["ma20"] = ma20
    return out


def _fill_daily_tail_change_pct(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """百度日 K 常缺涨跌幅字段，用相邻收盘推算。"""
    out: List[Dict[str, Any]] = []
    prev_close: Optional[float] = None
    for row in rows:
        item = dict(row)
        close = _safe_float(item.get("close"))
        if close and prev_close and prev_close > 0 and item.get("change_pct") is None:
            item["change_pct"] = round((close / prev_close - 1.0) * 100.0, 2)
        if close and close > 0:
            prev_close = close
        out.append(item)
    return out


def _gain_20d_from_tail(daily_tail: List[Dict[str, Any]]) -> Optional[float]:
    closes = [r.get("close") for r in daily_tail if r.get("close")]
    try:
        vals = [float(c) for c in closes if c]
    except (TypeError, ValueError):
        return None
    if len(vals) < 21:
        return None
    last = vals[-1]
    base = vals[-21]
    if base <= 0:
        return None
    return round((last / base - 1.0) * 100.0, 2)


def _evaluate_deep_rules(
    *,
    main_5d_yi: Optional[float],
    gain_20d: Optional[float],
    ma5: Optional[float],
    ma20: Optional[float],
    close: Optional[float],
    cfg: StockScreenConfig,
) -> List[RuleResult]:
    return [
        RuleResult(
            "r7_main_inflow_5d",
            "5日主力净流入",
            main_5d_yi is not None and main_5d_yi >= cfg.min_main_inflow_5d_yi,
            actual=main_5d_yi if main_5d_yi is not None else "数据缺失",
            threshold=f"≥ {cfg.min_main_inflow_5d_yi} 亿元",
            note="" if main_5d_yi is not None else "东财/备用源均未返回",
        ),
        RuleResult(
            "r8_gain_20d",
            "20日涨幅",
            gain_20d is not None
            and cfg.min_gain_20d_pct < gain_20d <= cfg.max_gain_20d_pct,
            actual=gain_20d,
            threshold=f"{cfg.min_gain_20d_pct}%–{cfg.max_gain_20d_pct}%",
        ),
        RuleResult(
            "r9_ma_bull",
            "MA5>MA20",
            ma5 is not None
            and ma20 is not None
            and ma5 > ma20 > 0,
            actual=f"MA5={ma5} MA20={ma20}",
            threshold="MA5 > MA20",
        ),
        RuleResult(
            "r10_above_ma5",
            "收盘>MA5",
            close is not None and ma5 is not None and close > ma5 > 0,
            actual=f"close={close} MA5={ma5}",
            threshold="收盘价 > MA5",
        ),
    ]


def _merge_rules(existing: List[RuleResult], extra: List[RuleResult]) -> List[RuleResult]:
    by_id = {r.rule_id: r for r in existing}
    for r in extra:
        by_id[r.rule_id] = r
    order = [rid for rid, _ in RULE_SPECS]
    return [by_id[rid] for rid in order if rid in by_id]


def _all_passed(rules: Sequence[RuleResult]) -> bool:
    return all(r.passed for r in rules)


def _batch_tencent(codes: Sequence[str], batch_size: int, sleep_s: float) -> Dict[str, Dict[str, Any]]:
    client = get_a_stock_data_client()
    out: Dict[str, Dict[str, Any]] = {}
    codes = [normalize_stock_code(c) for c in codes if c]
    for i in range(0, len(codes), batch_size):
        chunk = codes[i : i + batch_size]
        try:
            out.update(client.tencent_quote(chunk))
        except Exception as exc:
            logger.warning("[StockScreen] tencent_quote 批次失败: %s", exc)
        if sleep_s > 0 and i + batch_size < len(codes):
            time.sleep(sleep_s)
    return out


def run_stock_screen(cfg: StockScreenConfig) -> Dict[str, Any]:
    bd = _norm_bar_date(cfg.bar_date)
    spot = load_spot_universe(bd)
    logger.info("[StockScreen] spot 行数=%d 基准日=%s", len(spot), bd)

    candidates: List[Tuple[str, str, Optional[float], Optional[float], Optional[float]]] = []
    for _, row in spot.iterrows():
        code = normalize_stock_code(str(row.get("代码") or ""))
        name = str(row.get("名称") or code)
        if not code:
            continue
        turnover = _safe_float(row.get("换手率"))
        amount_yi = _spot_amount_yi(row)
        change_pct = _safe_float(row.get("涨跌幅"))
        rules = _evaluate_spot_rules(
            code,
            name,
            turnover_pct=turnover,
            amount_yi=amount_yi,
            change_pct=change_pct,
            cfg=cfg,
        )
        if all(r.passed for r in rules):
            candidates.append((code, name, turnover, amount_yi, change_pct))

    logger.info("[StockScreen] spot 预筛通过 %d 只", len(candidates))
    codes = [c[0] for c in candidates]
    quotes = _batch_tencent(codes, cfg.tencent_batch_size, cfg.tencent_sleep_s)

    after_quote: List[Tuple[str, str, Dict[str, Any]]] = []
    for code, name, turnover, amount_yi, change_pct in candidates:
        q = quotes.get(code) or {}
        if not q:
            continue
        qrules = _evaluate_quote_rules(q, cfg)
        spot_rules = _evaluate_spot_rules(
            code,
            name,
            turnover_pct=turnover,
            amount_yi=amount_yi,
            change_pct=change_pct,
            cfg=cfg,
        )
        merged = _merge_rules(spot_rules, qrules)
        if _all_passed(merged):
            after_quote.append((code, name, q))

    after_quote.sort(
        key=lambda x: float(x[2].get("amount_wan") or 0),
        reverse=True,
    )
    enrich_list = after_quote[: cfg.max_enrich]
    logger.info("[StockScreen] 腾讯+市值/量比通过 %d 只，深度补数 %d 只", len(after_quote), len(enrich_list))

    client = get_a_stock_data_client()
    passed: List[ScreenedStock] = []
    failed_partial: List[ScreenedStock] = []

    for code, name, q in enrich_list:
        spot_row = spot[spot["代码"] == code].iloc[0] if (spot["代码"] == code).any() else None
        turnover = _safe_float(spot_row.get("换手率")) if spot_row is not None else None
        amount_yi = _spot_amount_yi(spot_row) if spot_row is not None else None

        spot_chg = (
            _safe_float(spot_row.get("涨跌幅")) if spot_row is not None else None
        )
        base_rules = _merge_rules(
            _evaluate_spot_rules(
                code,
                name,
                turnover_pct=turnover,
                amount_yi=amount_yi,
                change_pct=spot_chg,
                cfg=cfg,
            ),
            _evaluate_quote_rules(q, cfg),
        )

        try:
            kline = _kline_as_of_bar_date(
                client.baidu_kline_with_ma(code, is_index=False),
                bd,
            )
        except Exception as exc:
            kline = {"status": "error", "error": str(exc)}
        main_5d, inflow_src = _fetch_main_inflow_5d_yi(code)

        if cfg.enrich_sleep_s > 0:
            time.sleep(cfg.enrich_sleep_s)

        full_tail = list(kline.get("daily_tail") or [])
        daily_tail = _fill_daily_tail_change_pct(full_tail[-cfg.daily_tail_n :])
        gain_20d = _gain_20d_from_tail(full_tail)
        ma5 = _safe_float(kline.get("ma5"))
        ma20 = _safe_float(kline.get("ma20"))
        close = _safe_float(kline.get("close")) or _safe_float(q.get("price"))

        deep = _evaluate_deep_rules(
            main_5d_yi=main_5d,
            gain_20d=gain_20d,
            ma5=ma5,
            ma20=ma20,
            close=close,
            cfg=cfg,
        )
        if inflow_src and deep:
            for r in deep:
                if r.rule_id == "r7_main_inflow_5d" and r.note == "":
                    r.note = f"来源 {inflow_src}"
        all_rules = _merge_rules(base_rules, deep)
        item = ScreenedStock(
            code=code,
            name=str(q.get("name") or name),
            price=_safe_float(q.get("price")),
            change_pct=spot_chg if spot_chg is not None else _safe_float(q.get("change_pct")),
            float_mcap_yi=_safe_float(q.get("float_mcap_yi")),
            vol_ratio=_safe_float(q.get("vol_ratio")),
            turnover_pct=_safe_float(q.get("turnover_pct")) or turnover,
            amount_yi=amount_yi,
            main_inflow_5d_yi=main_5d,
            gain_20d_pct=gain_20d,
            ma5=ma5,
            ma20=ma20,
            rules=all_rules,
            daily_tail=daily_tail,
            all_passed=_all_passed(all_rules),
        )
        if item.all_passed:
            passed.append(item)
        else:
            failed_partial.append(item)

    passed.sort(key=lambda s: s.main_inflow_5d_yi or 0, reverse=True)

    failure_counts: Dict[str, int] = {}
    for item in failed_partial:
        for r in item.rules:
            if not r.passed:
                failure_counts[r.rule_id] = failure_counts.get(r.rule_id, 0) + 1

    payload = {
        "bar_date": bd,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "config": asdict(cfg),
        "rule_specs": [{"id": rid, "label": lab} for rid, lab in RULE_SPECS],
        "stats": {
            "spot_rows": len(spot),
            "spot_prefilter": len(candidates),
            "after_tencent": len(after_quote),
            "enriched": len(enrich_list),
            "passed": len(passed),
            "failed_enrich": len(failed_partial),
        },
        "failure_counts": failure_counts,
        "passed": [s.to_dict() for s in passed],
    }
    return payload


def build_stock_screen_markdown(payload: Dict[str, Any], *, top_n: int = 80) -> str:
    bd = payload.get("bar_date", "")
    stats = payload.get("stats") or {}
    passed: List[Dict[str, Any]] = list(payload.get("passed") or [])[:top_n]
    lines = [
        f"# 规则选股报告（{bd}）",
        "",
        f"> 生成时间：{payload.get('generated_at')}  |  无 LLM，数据来自 spot + a-stock-data",
        "",
        "## 筛选统计",
        "",
        f"- 全市场 spot：**{stats.get('spot_rows')}** 只",
        f"- spot 预筛（非ST/板块/成交额/换手）：**{stats.get('spot_prefilter')}**",
        f"- 腾讯补全后（市值/量比）：**{stats.get('after_tencent')}**",
        f"- 深度补数（K线+5日主力）：**{stats.get('enriched')}**",
        f"- **最终入选：{stats.get('passed')} 只**（{len(RULE_SPECS)} 条规则全部通过）",
        "",
        "## 规则说明",
        "",
    ]
    for rid, lab in RULE_SPECS:
        lines.append(f"- **{rid}**：{lab}")
    lines.extend(["", "## 入选标的", ""])

    if not passed:
        lines.append(f"*今日无标的通过全部 {len(RULE_SPECS)} 条规则。*")
        fc = payload.get("failure_counts") or {}
        if fc:
            lines.extend(["", "## 深度补数未通过统计（按规则）", ""])
            id_to_label = dict(RULE_SPECS)
            for rid, cnt in sorted(fc.items(), key=lambda x: -x[1]):
                lines.append(f"- **{rid}**（{id_to_label.get(rid, rid)}）：{cnt} 只")
        return "\n".join(lines) + "\n"

    lines.append(
        "| 代码 | 名称 | 现价 | 日涨跌% | 流通市值(亿) | 量比 | 5日主力(亿) | 20日涨幅% |"
    )
    lines.append("|------|------|------|---------|--------------|------|-------------|-----------|")
    for s in passed:
        lines.append(
            f"| {s.get('code')} | {s.get('name')} | {s.get('price')} | {s.get('change_pct')} | "
            f"{s.get('float_mcap_yi')} | {s.get('vol_ratio')} | {s.get('main_inflow_5d_yi')} | "
            f"{s.get('gain_20d_pct')} |"
        )

    for s in passed:
        code = s.get("code")
        name = s.get("name")
        lines.extend(["", f"### {code} {name}", ""])
        lines.append("| 规则 | 阈值 | 实际值 | 结果 |")
        lines.append("|------|------|--------|------|")
        for r in s.get("rules") or []:
            mark = "通过" if r.get("passed") else "未过"
            note = f" ({r.get('note')})" if r.get("note") else ""
            lines.append(
                f"| {r.get('label')} | {r.get('threshold')} | {r.get('actual')}{note} | {mark} |"
            )
        tail = s.get("daily_tail") or []
        if tail:
            lines.extend(["", "**近{}日走势（百度日K，用于核对入选依据）**".format(len(tail)), ""])
            lines.append("| 日期 | 收盘 | 涨跌幅% |")
            lines.append("|------|------|---------|")
            for row in tail:
                lines.append(
                    f"| {row.get('date')} | {row.get('close')} | {row.get('change_pct')} |"
                )
        lines.append("")

    return "\n".join(lines)


def save_stock_screen_artifacts(
    payload: Dict[str, Any],
    md_body: str,
) -> Tuple[Path, Path]:
    bd = str(payload.get("bar_date") or "")[:10]
    tag = bd.replace("-", "")
    data_dir = _screen_data_dir()
    json_path = data_dir / f"{bd}.json"
    report_path = _repo_root() / "reports" / f"stock_screen_{tag}.md"
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(md_body, encoding="utf-8")
    return json_path, report_path


def config_from_env(bar_date: str) -> StockScreenConfig:
    def _f(name: str, default: float) -> float:
        try:
            return float(os.getenv(name, str(default)))
        except (TypeError, ValueError):
            return default

    def _i(name: str, default: int) -> int:
        try:
            return int(os.getenv(name, str(default)))
        except (TypeError, ValueError):
            return default

    return StockScreenConfig(
        bar_date=bar_date,
        float_mcap_min_yi=_f("STOCK_SCREEN_FLOAT_MCAP_MIN_YI", 30.0),
        float_mcap_max_yi=_f("STOCK_SCREEN_FLOAT_MCAP_MAX_YI", 1800.0),
        min_amount_yi=_f("STOCK_SCREEN_MIN_AMOUNT_YI", 1.0),
        turnover_min_pct=_f("STOCK_SCREEN_TURNOVER_MIN_PCT", 1.0),
        turnover_max_pct=_f("STOCK_SCREEN_TURNOVER_MAX_PCT", 20.0),
        min_vol_ratio=_f("STOCK_SCREEN_MIN_VOL_RATIO", 1.2),
        min_day_change_pct=_f("STOCK_SCREEN_MIN_DAY_CHANGE_PCT", -3.0),
        max_day_change_pct=_f("STOCK_SCREEN_MAX_DAY_CHANGE_PCT", 9.0),
        min_main_inflow_5d_yi=_f("STOCK_SCREEN_MIN_MAIN_INFLOW_5D_YI", 0.5),
        min_gain_20d_pct=_f("STOCK_SCREEN_MIN_GAIN_20D_PCT", 0.0),
        max_gain_20d_pct=_f("STOCK_SCREEN_MAX_GAIN_20D_PCT", 50.0),
        max_enrich=_i("STOCK_SCREEN_MAX_ENRICH", 250),
        report_top_n=_i("STOCK_SCREEN_REPORT_TOP_N", 80),
    )
