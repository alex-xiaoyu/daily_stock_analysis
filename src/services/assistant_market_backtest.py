# -*- coding: utf-8 -*-
"""
极致大盘分析回测：T 日 assistant_market 预测 vs T+1 实际大盘。

验：第四节情景 A/B/C、情绪阶段、板块流入预测（规则判定）。
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Tuple

from src.services.assistant_backtest_common import (
    is_eval_pending,
    latest_closed_bar_date,
    parse_signal_date_from_market_filename,
    parse_signal_date_from_market_md,
    resolve_eval_trade_date,
    save_backtest_artifacts,
)
from src.services.short_term_assistant_practice import (
    _read_market_md_body,
    _market_md_filename,
)
from src.services.short_term_market_facts import build_market_facts_for_chat

_RE_SCENARIO_ROW = re.compile(
    r"\*\*([ABC])\s*[–\-—.]?\s*([^*|]+?)\s*\*\*\s*\|\s*(\d+)\s*%",
    re.I,
)
_RE_EMOTION_PHASE = re.compile(
    r"(退潮|冰点|发酵|主升|高潮|分歧|震荡|回暖|混沌)",
    re.I,
)
_RE_INFLOW_SECTORS = re.compile(
    r"流入端[^：:\n]*[：:]([^\n【]+)",
    re.I,
)


def parse_scenarios_from_market_md(text: str) -> List[Dict[str, Any]]:
    """第四节情景表：A/B/C + 概率。"""
    out: List[Dict[str, Any]] = []
    sec_m = re.search(
        r"(?:四、|###\s*四、)[^\n]*(?:情景|预测)",
        text or "",
        re.I,
    )
    block = text[sec_m.start() :] if sec_m else text
    if sec_m:
        end_m = re.search(r"(?:五、|###\s*五、)", block)
        if end_m:
            block = block[: end_m.start()]
    for m in _RE_SCENARIO_ROW.finditer(block):
        out.append(
            {
                "key": m.group(1).upper(),
                "label": m.group(2).strip(),
                "probability_pct": int(m.group(3)),
            }
        )
    return out


def parse_predicted_emotion(text: str) -> Optional[str]:
    """从总结/情绪段提取主阶段关键词。"""
    for sec in ("七、总结", "情绪阶段", "资金真实意图", "emotion"):
        m = re.search(sec + r"[^\n]{0,200}", text or "", re.I | re.S)
        chunk = m.group(0) if m else text
        hits = _RE_EMOTION_PHASE.findall(chunk)
        if hits:
            return hits[0]
    hits = _RE_EMOTION_PHASE.findall(text or "")
    return hits[0] if hits else None


def parse_inflow_sectors(text: str) -> List[str]:
    m = _RE_INFLOW_SECTORS.search(text or "")
    if not m:
        return []
    chunk = m.group(1)
    names: List[str] = []
    for token in re.findall(r"[\u4e00-\u9fff]{2,12}", chunk):
        if token in (
            "累计",
            "涨幅",
            "亿元",
            "主力",
            "资金",
            "通信",
            "线缆",
            "生产",
            "供应",
            "热力",
            "安装",
            "建筑",
            "约",
        ):
            continue
        if token not in names:
            names.append(token)
    return names[:6]


def _index_change_pct(facts: Optional[Dict[str, Any]], code: str = "000001") -> Optional[float]:
    if not facts:
        return None
    for row in facts.get("indices") or []:
        if str(row.get("code") or "").zfill(6)[-6:] == code[-6:]:
            try:
                return float(row.get("change_pct"))
            except (TypeError, ValueError):
                pass
    return None


def _broken_rate(facts: Optional[Dict[str, Any]]) -> Optional[float]:
    lps = (facts or {}).get("limit_pool_summary") or {}
    try:
        br = lps.get("broken_rate")
        return float(br) if br is not None else None
    except (TypeError, ValueError):
        return None


def _up_down_ratio(facts: Optional[Dict[str, Any]]) -> Tuple[Optional[int], Optional[int]]:
    stats = (facts or {}).get("market_stats") or {}
    try:
        up = int(stats.get("up_count") or 0)
        down = int(stats.get("down_count") or 0)
        return up, down
    except (TypeError, ValueError):
        return None, None


def _main_force_net_yi(facts: Optional[Dict[str, Any]]) -> Optional[float]:
    cf = (facts or {}).get("capital_flows") or {}
    mf = cf.get("market_main_force") if isinstance(cf.get("market_main_force"), dict) else {}
    if not mf:
        mf = cf
    for key in ("net_amount_yi", "net_inflow_yi", "net_amount"):
        if mf.get(key) is not None:
            try:
                return float(mf[key])
            except (TypeError, ValueError):
                pass
    return None


def _northbound_net_yi(facts: Optional[Dict[str, Any]]) -> Optional[float]:
    cf = (facts or {}).get("capital_flows") or {}
    nb = cf.get("northbound") if isinstance(cf.get("northbound"), dict) else {}
    for key in ("net_amount_yi", "net_inflow_yi", "net_amount"):
        if nb.get(key) is not None:
            try:
                return float(nb[key])
            except (TypeError, ValueError):
                pass
    return None


def classify_eval_scenario(facts: Optional[Dict[str, Any]]) -> str:
    """用 T+1 事实粗判情景 A/B/C。"""
    sh = _index_change_pct(facts, "000001")
    br = _broken_rate(facts)
    up, down = _up_down_ratio(facts)
    mf = _main_force_net_yi(facts)
    nb = _northbound_net_yi(facts)
    lps = (facts or {}).get("limit_pool_summary") or {}
    max_boards = int(lps.get("max_boards") or 0)

    weak_market = False
    if sh is not None and sh < -0.25:
        weak_market = True
    if up is not None and down is not None and down > up * 1.15:
        weak_market = True
    if br is not None and br >= 0.45:
        weak_market = True
    if mf is not None and mf < -800:
        weak_market = True

    rebound = False
    if sh is not None and sh > 0.35:
        rebound = True
    if nb is not None and nb > 200:
        rebound = True
    if mf is not None and mf > 0:
        rebound = True

    rotation = False
    if br is not None and br < 0.40 and max_boards >= 3:
        rotation = True
    if not weak_market and not rebound and sh is not None and abs(sh) <= 0.8:
        rotation = True

    if weak_market and not rebound:
        return "A"
    if rebound and not weak_market:
        return "B"
    if rotation:
        return "C"
    if weak_market:
        return "A"
    if rebound:
        return "B"
    return "C"


def _sector_names_top(facts: Optional[Dict[str, Any]], *, top: bool = True) -> List[str]:
    key = "sector_top5" if top else "sector_bottom5"
    rows = (facts or {}).get(key) or []
    out: List[str] = []
    for row in rows:
        if isinstance(row, dict):
            n = str(row.get("name") or row.get("sector") or "").strip()
            if n:
                out.append(n)
    return out


def _sector_direction_hit(
    predicted: List[str],
    eval_facts: Optional[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """预测流入板块是否在 eval 日涨幅榜前列出现。"""
    top = _sector_names_top(eval_facts, top=True)
    results: List[Dict[str, Any]] = []
    for name in predicted:
        hit = any(name[:2] in t or t in name for t in top)
        chg = None
        for row in (eval_facts or {}).get("sector_top5") or []:
            rn = str(row.get("name") or "")
            if name[:2] in rn or rn in name:
                try:
                    chg = float(row.get("change_pct"))
                except (TypeError, ValueError):
                    pass
                break
        results.append(
            {
                "sector": name,
                "hit_top5": hit,
                "eval_change_pct": chg,
            }
        )
    return results


def _emotion_hit(predicted: Optional[str], eval_facts: Optional[Dict[str, Any]]) -> Optional[bool]:
    if not predicted:
        return None
    em = (eval_facts or {}).get("emotion") or {}
    actual = str(em.get("phase_label") or em.get("phase") or "")
    sub = str(em.get("sub_phase") or "")
    blob = f"{actual} {sub}"
    if predicted in blob:
        return True
    # 粗映射
    bearish = {"退潮", "冰点", "分歧"}
    if predicted in bearish and any(k in blob for k in ("退潮", "divergence", "ice")):
        return True
    return False


def run_assistant_market_backtest(
    signal_date: str,
    *,
    fetcher: Optional[Any] = None,
    force: bool = False,
) -> Dict[str, Any]:
    """
    对单日极致复盘做 T+1 验证。未收盘则 pending=True。
    """
    from data_provider.base import DataFetcherManager

    bd = (signal_date or "").strip()[:10]
    mp = _market_md_filename(bd)
    if not mp.is_file():
        raise FileNotFoundError(f"未找到 assistant_market 归档: {mp.name}")

    md_body = _read_market_md_body(mp)
    sig_s = parse_signal_date_from_market_md(md_body) or bd
    sig_d = datetime.strptime(sig_s, "%Y-%m-%d").date()

    fetcher = fetcher or DataFetcherManager()
    eval_d = resolve_eval_trade_date(sig_d, fetcher=fetcher)
    if eval_d is None:
        raise RuntimeError(f"无法解析 {sig_s} 的下一交易日")

    latest = latest_closed_bar_date()
    pending, pending_reason = is_eval_pending(eval_d, latest_closed=latest)

    scenarios = parse_scenarios_from_market_md(md_body)
    predicted_primary = (
        max(scenarios, key=lambda x: x.get("probability_pct") or 0)["key"]
        if scenarios
        else None
    )
    predicted_emotion = parse_predicted_emotion(md_body)
    inflow_sectors = parse_inflow_sectors(md_body)

    payload: Dict[str, Any] = {
        "kind": "assistant_market",
        "signal_date": sig_s,
        "eval_date": eval_d.isoformat(),
        "report_file": mp.name,
        "pending": pending,
        "pending_reason": pending_reason if pending else "",
        "predicted": {
            "primary_scenario": predicted_primary,
            "scenarios": scenarios,
            "emotion_keyword": predicted_emotion,
            "inflow_sectors": inflow_sectors,
        },
        "actual": {},
        "scores": {},
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }

    if pending:
        payload["scores"] = {
            "scenario_hit": None,
            "emotion_hit": None,
            "inflow_hit_rate": None,
        }
        md = _format_market_backtest_md(payload)
        save_backtest_artifacts("market", sig_s, payload, markdown=md)
        return payload

    eval_facts = build_market_facts_for_chat(eval_d.isoformat(), cache_only=True)
    actual_scenario = classify_eval_scenario(eval_facts)
    scenario_hit = (
        predicted_primary == actual_scenario if predicted_primary else None
    )
    emotion_hit = _emotion_hit(predicted_emotion, eval_facts)
    sector_checks = _sector_direction_hit(inflow_sectors, eval_facts)
    inflow_hits = [x for x in sector_checks if x.get("hit_top5")]
    inflow_rate = (
        round(len(inflow_hits) / len(sector_checks), 3) if sector_checks else None
    )

    payload["actual"] = {
        "scenario": actual_scenario,
        "emotion": (eval_facts or {}).get("emotion"),
        "indices_sh_change_pct": _index_change_pct(eval_facts),
        "broken_rate": _broken_rate(eval_facts),
        "up_count": _up_down_ratio(eval_facts)[0],
        "down_count": _up_down_ratio(eval_facts)[1],
        "main_force_net_yi": _main_force_net_yi(eval_facts),
        "northbound_net_yi": _northbound_net_yi(eval_facts),
        "sector_top5": _sector_names_top(eval_facts, top=True),
        "sector_checks": sector_checks,
    }
    payload["scores"] = {
        "scenario_hit": scenario_hit,
        "emotion_hit": emotion_hit,
        "inflow_hit_rate": inflow_rate,
        "overall_ok": bool(scenario_hit) and (emotion_hit is not False),
    }

    md = _format_market_backtest_md(payload)
    save_backtest_artifacts("market", sig_s, payload, markdown=md)
    return payload


def run_all_market_backtests(
    *,
    only_pending: bool = False,
) -> List[Dict[str, Any]]:
    from src.services.assistant_backtest_common import (
        list_signal_dates_from_glob,
        load_backtest_json,
    )

    results: List[Dict[str, Any]] = []
    for sig in list_signal_dates_from_glob("assistant_market_*.md"):
        if only_pending:
            prev = load_backtest_json("market", sig)
            if prev and not prev.get("pending"):
                continue
        try:
            results.append(run_assistant_market_backtest(sig))
        except Exception as exc:
            results.append({"signal_date": sig, "error": str(exc)})
    return results


def _format_market_backtest_md(payload: Dict[str, Any]) -> str:
    sig = payload.get("signal_date") or ""
    ev = payload.get("eval_date") or ""
    lines = [
        f"# 极致大盘回测（信号日 {sig} → 验证日 {ev}）",
        "",
        f"> 生成：{payload.get('generated_at')}  |  来源：`{payload.get('report_file')}`",
        "",
    ]
    if payload.get("pending"):
        lines.append(f"**状态：待验证** — {payload.get('pending_reason')}")
        lines.append("")
        pred = payload.get("predicted") or {}
        lines.append("## 已解析预测（待 T+1 收盘后核对）")
        lines.append(f"- 主情景：**{pred.get('primary_scenario')}**")
        for s in pred.get("scenarios") or []:
            lines.append(
                f"  - {s.get('key')}: {s.get('label')} ({s.get('probability_pct')}%)"
            )
        lines.append(f"- 情绪关键词：{pred.get('emotion_keyword')}")
        lines.append(f"- 流入板块：{', '.join(pred.get('inflow_sectors') or [])}")
        return "\n".join(lines)

    pred = payload.get("predicted") or {}
    act = payload.get("actual") or {}
    sc = payload.get("scores") or {}
    lines.extend(
        [
            "## 情景预测",
            f"- 预测主情景：**{pred.get('primary_scenario')}**",
            f"- 实际归类：**{act.get('scenario')}**",
            f"- 命中：**{'是' if sc.get('scenario_hit') else '否'}**",
            "",
            "## 情绪",
            f"- 预测：{pred.get('emotion_keyword')}",
            f"- 实际 phase：{(act.get('emotion') or {}).get('phase')} / "
            f"{(act.get('emotion') or {}).get('sub_phase')}",
            f"- 命中：**{'是' if sc.get('emotion_hit') else '否' if sc.get('emotion_hit') is False else '—'}**",
            "",
            "## 验证日关键数据",
            f"- 上证涨跌：{act.get('indices_sh_change_pct')}%",
            f"- 炸板率：{act.get('broken_rate')}",
            f"- 涨跌家数：{act.get('up_count')} / {act.get('down_count')}",
            f"- 主力净流入(亿)：{act.get('main_force_net_yi')}",
            f"- 北向(亿)：{act.get('northbound_net_yi')}",
            f"- 涨幅 Top5：{', '.join(act.get('sector_top5') or [])}",
            "",
            "## 流入板块预测",
        ]
    )
    for row in act.get("sector_checks") or []:
        mark = "✓" if row.get("hit_top5") else "✗"
        lines.append(
            f"- {mark} {row.get('sector')}（eval Top5 命中={row.get('hit_top5')}）"
        )
    lines.append("")
    lines.append(
        f"**综合**：{'通过' if sc.get('overall_ok') else '需复盘修正'} "
        f"（流入命中率 {sc.get('inflow_hit_rate')}）"
    )
    return "\n".join(lines)
