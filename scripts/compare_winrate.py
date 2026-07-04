#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
长期观察：每日推荐（强势表） vs 短线复盘推荐 的次日胜率对比。

用法：
  python3 scripts/compare_winrate.py

输出：
- 更新 data/winrate_compare_history.json（按 base_date 去重合并）
- stdout 打印 Markdown 表格（默认展示最近 60 行）

表格按 **eval_date（验证交易日）** 对齐一行，两边统计的都是「这一天的涨跌结果」：

- **DP**：`daily_picks_history.date` = 目标交易日 = eval_date；昨收 = ref_bar_date（通常为 eval 的前一交易日）。
  例：eval=2026-05-29 → 验证的是 5/28 晚间/报告里「目标 5/29」的强势表在 5/29 的表现。
- **ST**：从 `short_term_review_*.md` 抽推荐；signal = 报告「技术面基准日」；eval = 基准日的下一交易日。
- **AP**：从 `assistant_practice_*.md`（Web 小助手归档）抽推荐；signal = 「行情基准日」；eval = 基准日的下一交易日。

未收盘：eval_date > 最近已收盘 K 线日时，胜率显示 `-`（不拿实时价凑数）。

统一口径：
- close_win_rate：eval 日收盘相对 ref_bar_date 收盘为正的比例（status=ok）
- discipline_win_rate：可交易区内 (收盘-开盘)/开盘 为正的比例（tradable=true）
"""

from __future__ import annotations

import json
import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

_REPO = Path(__file__).resolve().parents[1]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

from data_provider.base import DataFetcherManager
from src.core.trading_calendar import get_effective_trading_date
from src.services.daily_picks_regime import MarketRegime
from src.services.daily_picks_validation import validate_pick_outcome
from src.services.short_term_assistant_practice import (
    extract_assistant_reco_codes,
    parse_bar_date_from_practice_filename,
    parse_bar_date_from_practice_md,
)

HISTORY_PATH = _REPO / "data" / "winrate_compare_history.json"
DAILY_PICKS_PATH = _REPO / "data" / "daily_picks_history.json"
REPORT_MD_PATH = _REPO / "reports" / "winrate_compare.md"


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


def _write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def _latest_closed_bar_date() -> date:
    """最近一根已走完的 A 股交易日（收盘后 effective）。"""
    return get_effective_trading_date("cn")


def _parse_bar_date_from_report(md_text: str) -> Optional[date]:
    m = re.search(r"技术面基准日[：:]\s*(\d{4}-\d{2}-\d{2})", md_text)
    if not m:
        return None
    try:
        return datetime.strptime(m.group(1), "%Y-%m-%d").date()
    except ValueError:
        return None


def _parse_report_date_from_filename(path: Path) -> Optional[date]:
    m = re.search(r"short_term_review_(\d{8})\.md$", path.name)
    if not m:
        return None
    try:
        return datetime.strptime(m.group(1), "%Y%m%d").date()
    except ValueError:
        return None


def _extract_short_term_reco_codes(md_text: str, *, max_codes: int = 10) -> List[str]:
    """
    从短线报告里提取「明天推荐个股」表格的代码列（默认最多 10 只，与 LLM 表一致）。

    兼容表格行：
      | 1 | 600172 | 黄河旋风 | ...
    """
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


def _empty_stats(*, pending: bool = False, reason: str = "") -> Dict[str, Any]:
    return {
        "ok": 0,
        "close_wins": 0,
        "tradable": 0,
        "discipline_wins": 0,
        "close_win_rate": None,
        "discipline_win_rate": None,
        "pending": pending,
        "pending_reason": reason,
    }


def _agg_from_outcomes(rows: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    ok = [r for r in rows if r.get("status") == "ok"]
    tradable = [r for r in ok if r.get("tradable")]
    close_wins = [r for r in ok if (r.get("close_chg_pct") or 0) > 0]
    day_wins = [r for r in tradable if (r.get("day_return_pct") or 0) > 0]
    return {
        "ok": len(ok),
        "close_wins": len(close_wins),
        "tradable": len(tradable),
        "discipline_wins": len(day_wins),
        "close_win_rate": round(len(close_wins) / len(ok), 3) if ok else None,
        "discipline_win_rate": round(len(day_wins) / len(tradable), 3)
        if tradable
        else None,
    }


def _compute_daily_picks_strong_rows(
    *,
    latest_closed: date,
) -> Dict[str, Dict[str, Any]]:
    """
    从 daily_picks_history.json 读取已回填 outcome 的强势表（momentum_picks）。
    返回：eval_date（= 目标交易日）-> 聚合结果
    """
    hist = _read_json(DAILY_PICKS_PATH, default=[])
    out: Dict[str, Dict[str, Any]] = {}
    for entry in hist:
        base = str(entry.get("date") or "")
        outcome = entry.get("outcome") or {}
        if outcome.get("status") not in ("complete", "partial"):
            continue
        picks = outcome.get("momentum_picks") or []
        if not isinstance(picks, list) or not picks:
            continue
        eval_d = str(outcome.get("target_trade_date") or base)
        try:
            eval_dt = datetime.strptime(eval_d, "%Y-%m-%d").date()
        except ValueError:
            continue
        payload: Dict[str, Any] = {
            "eval_date": eval_d,
            "signal_date": outcome.get("ref_bar_date"),
            "target_trade_date": eval_d,
            "ref_bar_date": outcome.get("ref_bar_date"),
            "source": "daily_picks",
            "outcome_status": outcome.get("status"),
        }
        if eval_dt > latest_closed:
            payload.update(
                _empty_stats(
                    pending=True,
                    reason=f"目标交易日 {eval_d} 尚未收盘",
                )
            )
        else:
            payload.update(_agg_from_outcomes(picks))
        out[eval_d] = payload
    return out


def _find_next_trade_day_with_bars(
    fetcher: DataFetcherManager,
    code: str,
    *,
    ref_bar_date: date,
    max_lookahead_days: int = 10,
) -> Optional[date]:
    regime = MarketRegime.CONSOLIDATION
    for i in range(1, max_lookahead_days + 1):
        tgt = ref_bar_date + timedelta(days=i)
        out = validate_pick_outcome(
            {"code": code, "name": code, "track": "momentum", "today_change_pct": 0.0},
            target_trade_date=tgt,
            ref_bar_date=ref_bar_date,
            regime=regime,
            fetcher=fetcher,
            allow_intraday=True,
        )
        if out.get("status") == "ok":
            return tgt
    return None


def _compute_short_term_rows(
    fetcher: DataFetcherManager,
    *,
    latest_closed: date,
) -> Dict[str, Dict[str, Any]]:
    """
    从短线报告提取推荐，按 eval_date（基准日的下一交易日）聚合胜率。
    返回：eval_date -> 聚合结果
    """
    out: Dict[str, Dict[str, Any]] = {}
    for p in sorted((_REPO / "reports").glob("short_term_review_*.md")):
        report_d = _parse_report_date_from_filename(p)
        if report_d is None:
            continue
        text = p.read_text(encoding="utf-8")
        codes = _extract_short_term_reco_codes(text)
        if not codes:
            continue
        bar_d = _parse_bar_date_from_report(text) or report_d
        tgt = _find_next_trade_day_with_bars(fetcher, codes[0], ref_bar_date=bar_d)
        if tgt is None:
            continue

        eval_key = tgt.isoformat()
        payload: Dict[str, Any] = {
            "eval_date": eval_key,
            "signal_date": bar_d.isoformat(),
            "report_date": report_d.isoformat(),
            "target_trade_date": eval_key,
            "ref_bar_date": bar_d.isoformat(),
            "codes": codes,
            "source": "short_term_review",
        }
        if tgt > latest_closed:
            payload.update(
                _empty_stats(
                    pending=True,
                    reason=f"验证日 {eval_key} 尚未收盘（最近已收盘 {latest_closed}）",
                )
            )
            out[eval_key] = payload
            continue

        rows: List[Dict[str, Any]] = []
        for code in codes:
            rows.append(
                validate_pick_outcome(
                    {
                        "code": code,
                        "name": code,
                        "track": "momentum",
                        "today_change_pct": 0.0,
                    },
                    target_trade_date=tgt,
                    ref_bar_date=bar_d,
                    regime=MarketRegime.CONSOLIDATION,
                    fetcher=fetcher,
                    allow_intraday=False,
                )
            )
        payload.update(_agg_from_outcomes(rows))
        out[eval_key] = payload
    return out


def _compute_assistant_practice_rows(
    fetcher: DataFetcherManager,
    *,
    latest_closed: date,
) -> Dict[str, Dict[str, Any]]:
    """Web 小助手归档 assistant_practice_*.md → eval_date 聚合胜率。"""
    out: Dict[str, Dict[str, Any]] = {}
    for p in sorted((_REPO / "reports").glob("assistant_practice_*.md")):
        text = p.read_text(encoding="utf-8")
        codes = extract_assistant_reco_codes(text)
        if not codes:
            continue
        bar_s = parse_bar_date_from_practice_md(text) or parse_bar_date_from_practice_filename(p)
        if not bar_s:
            continue
        try:
            bar_d = datetime.strptime(bar_s, "%Y-%m-%d").date()
        except ValueError:
            continue
        tgt = _find_next_trade_day_with_bars(fetcher, codes[0], ref_bar_date=bar_d)
        if tgt is None:
            continue
        eval_key = tgt.isoformat()
        payload: Dict[str, Any] = {
            "eval_date": eval_key,
            "signal_date": bar_d.isoformat(),
            "report_file": p.name,
            "target_trade_date": eval_key,
            "ref_bar_date": bar_d.isoformat(),
            "codes": codes,
            "source": "assistant_practice",
        }
        if tgt > latest_closed:
            payload.update(
                _empty_stats(
                    pending=True,
                    reason=f"验证日 {eval_key} 尚未收盘（最近已收盘 {latest_closed}）",
                )
            )
            out[eval_key] = payload
            continue
        rows: List[Dict[str, Any]] = []
        for code in codes:
            rows.append(
                validate_pick_outcome(
                    {
                        "code": code,
                        "name": code,
                        "track": "momentum",
                        "today_change_pct": 0.0,
                    },
                    target_trade_date=tgt,
                    ref_bar_date=bar_d,
                    regime=MarketRegime.CONSOLIDATION,
                    fetcher=fetcher,
                    allow_intraday=False,
                )
            )
        payload.update(_agg_from_outcomes(rows))
        out[eval_key] = payload
    return out


def _merge_history(
    existing: List[Dict[str, Any]],
    *,
    daily_rows: Dict[str, Dict[str, Any]],
    short_rows: Dict[str, Dict[str, Any]],
    assistant_rows: Optional[Dict[str, Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    idx: Dict[str, Dict[str, Any]] = {}
    for row in existing:
        key = str(row.get("eval_date") or row.get("base_date") or "")
        if key:
            idx[key] = dict(row)

    ap_rows = assistant_rows or {}
    all_dates = set(daily_rows.keys()) | set(short_rows.keys()) | set(ap_rows.keys())
    for eval_d in sorted(all_dates):
        cur = dict(idx.get(eval_d) or {"eval_date": eval_d, "base_date": eval_d})
        cur["eval_date"] = eval_d
        cur["base_date"] = eval_d
        if eval_d in daily_rows:
            cur["daily_picks_strong"] = daily_rows[eval_d]
        if eval_d in short_rows:
            cur["short_term_reco"] = short_rows[eval_d]
        if eval_d in ap_rows:
            cur["assistant_practice"] = ap_rows[eval_d]
        idx[eval_d] = cur

    return [idx[k] for k in sorted(idx.keys())]


def _fmt_rate(v: Any) -> str:
    if v is None:
        return "-"
    try:
        return f"{float(v) * 100:.1f}%"
    except Exception:
        return "-"


def _print_markdown_table(rows: List[Dict[str, Any]], tail: int = 60) -> None:
    show = rows[-tail:] if tail > 0 else rows
    headers = [
        "eval_date",
        "DP close",
        "DP discipline",
        "DP n(ok/tradable)",
        "ST close",
        "ST discipline",
        "ST n(ok/tradable)",
        "AP close",
        "AP discipline",
        "AP n(ok/tradable)",
    ]
    print("| " + " | ".join(headers) + " |")
    print("| " + " | ".join(["---"] * len(headers)) + " |")
    for r in show:
        dp = r.get("daily_picks_strong") or {}
        st = r.get("short_term_reco") or {}
        ap = r.get("assistant_practice") or {}
        print(
            "| "
            + " | ".join(
                [
                    str(r.get("eval_date") or r.get("base_date") or ""),
                    _fmt_rate(dp.get("close_win_rate")),
                    _fmt_rate(dp.get("discipline_win_rate")),
                    f"{dp.get('ok') or 0}/{dp.get('tradable') or 0}",
                    _fmt_rate(st.get("close_win_rate")),
                    _fmt_rate(st.get("discipline_win_rate")),
                    f"{st.get('ok') or 0}/{st.get('tradable') or 0}",
                    _fmt_rate(ap.get("close_win_rate")),
                    _fmt_rate(ap.get("discipline_win_rate")),
                    f"{ap.get('ok') or 0}/{ap.get('tradable') or 0}",
                ]
            )
            + " |"
        )


def _build_markdown(rows: List[Dict[str, Any]], tail: int = 60) -> str:
    from io import StringIO

    buf = StringIO()
    buf.write("# 胜率对比（每日推荐 vs CLI复盘 vs 小助手实战）\n\n")
    buf.write(f"> 自动生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n\n")
    buf.write(
        "- **eval_date**：验证交易日（这一行统计的是该日涨跌结果）\n"
        "- **DP**：`daily_picks_history.date` = eval_date（目标交易日）；"
        "signal = ref_bar_date（通常 eval 前一日）\n"
        "- **ST**：signal = CLI 报告「技术面基准日」；eval = signal 的下一交易日\n"
        "- **AP**：signal = 小助手归档「行情基准日」；eval = signal 的下一交易日\n"
        "- **未收盘**：eval > 最近已收盘日时 ST/DP/AP 胜率显示 `-`\n"
        "- close = eval 日收盘相对 ref 收盘为正；discipline = 可交易区内开盘买收盘卖为正\n\n"
    )
    # reuse printing logic by temporarily redirecting stdout-like writes
    show = rows[-tail:] if tail > 0 else rows
    headers = [
        "eval_date",
        "DP close",
        "DP discipline",
        "DP n(ok/tradable)",
        "ST close",
        "ST discipline",
        "ST n(ok/tradable)",
        "AP close",
        "AP discipline",
        "AP n(ok/tradable)",
    ]
    buf.write("| " + " | ".join(headers) + " |\n")
    buf.write("| " + " | ".join(["---"] * len(headers)) + " |\n")
    for r in show:
        dp = r.get("daily_picks_strong") or {}
        st = r.get("short_term_reco") or {}
        ap = r.get("assistant_practice") or {}
        buf.write(
            "| "
            + " | ".join(
                [
                    str(r.get("eval_date") or r.get("base_date") or ""),
                    _fmt_rate(dp.get("close_win_rate")),
                    _fmt_rate(dp.get("discipline_win_rate")),
                    f"{dp.get('ok') or 0}/{dp.get('tradable') or 0}",
                    _fmt_rate(st.get("close_win_rate")),
                    _fmt_rate(st.get("discipline_win_rate")),
                    f"{st.get('ok') or 0}/{st.get('tradable') or 0}",
                    _fmt_rate(ap.get("close_win_rate")),
                    _fmt_rate(ap.get("discipline_win_rate")),
                    f"{ap.get('ok') or 0}/{ap.get('tradable') or 0}",
                ]
            )
            + " |\n"
        )
    return buf.getvalue()


def main() -> int:
    existing = _read_json(HISTORY_PATH, default=[])
    if not isinstance(existing, list):
        existing = []

    latest_closed = _latest_closed_bar_date()
    daily_rows = _compute_daily_picks_strong_rows(latest_closed=latest_closed)
    fetcher = DataFetcherManager()
    short_rows = _compute_short_term_rows(fetcher, latest_closed=latest_closed)
    assistant_rows = _compute_assistant_practice_rows(fetcher, latest_closed=latest_closed)

    merged = _merge_history(
        existing,
        daily_rows=daily_rows,
        short_rows=short_rows,
        assistant_rows=assistant_rows,
    )
    _write_json(HISTORY_PATH, merged)

    print(f"Updated: {HISTORY_PATH}")
    print()
    _print_markdown_table(merged, tail=60)
    REPORT_MD_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_MD_PATH.write_text(_build_markdown(merged, tail=120), encoding="utf-8")
    print()
    print(f"Wrote: {REPORT_MD_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

