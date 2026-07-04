# -*- coding: utf-8 -*-
"""
次日推荐回测：T 日 assistant_practice 推荐 vs T+1 个股表现。

逐票：收盘胜率、纪律可交易、close_chg_pct；按方向/打法聚合。
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime
from typing import Any, Dict, List, Optional

from data_provider.base import DataFetcherManager
from src.services.assistant_backtest_common import (
    is_eval_pending,
    latest_closed_bar_date,
    resolve_eval_trade_date,
    save_backtest_artifacts,
)
from src.services.daily_picks_regime import MarketRegime
from src.services.daily_picks_validation import validate_pick_outcome
from src.services.practice_reco_structure import (
    extract_buy_prices_from_segment,
    extract_direction_title,
    extract_ticket_segments,
    split_reco_direction_blocks,
)
from src.services.short_term_assistant_practice import (
    _md_filename,
    extract_assistant_reco_codes,
    parse_bar_date_from_practice_filename,
    parse_bar_date_from_practice_md,
    split_practice_sections,
)

_RE_PLAY_TYPE = re.compile(r"【([^】]+)】")


def _load_practice_archive_meta(bar_date: str) -> Dict[str, Any]:
    from src.services.short_term_assistant_practice import _json_path

    jp = _json_path(bar_date)
    if not jp.is_file():
        return {}
    try:
        data = json.loads(jp.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        return {}


def _parse_play_type(direction_title: str) -> str:
    m = _RE_PLAY_TYPE.search(direction_title or "")
    return (m.group(1) if m else "未知").strip()


def _backtest_one_ticket(
    row: Dict[str, str],
    *,
    signal_date: date,
    eval_date: date,
    fetcher: DataFetcherManager,
) -> Dict[str, Any]:
    code = row["code"]
    segment = row.get("segment") or ""
    out = validate_pick_outcome(
        {
            "code": code,
            "name": row.get("name") or code,
            "track": "momentum",
            "today_change_pct": 0.0,
        },
        target_trade_date=eval_date,
        ref_bar_date=signal_date,
        regime=MarketRegime.CONSOLIDATION,
        fetcher=fetcher,
        allow_intraday=False,
    )
    buy_prices = extract_buy_prices_from_segment(segment)
    buy_max = max(buy_prices) if buy_prices else None
    ref_close = out.get("ref_close")
    low_px = out.get("low")
    close_chg = out.get("close_chg_pct")
    close_win = close_chg is not None and float(close_chg) > 0
    fillable = None
    if buy_max is not None and low_px is not None:
        try:
            fillable = float(low_px) <= float(buy_max) * 1.002
        except (TypeError, ValueError):
            fillable = None

    result: Dict[str, Any] = {
        "code": code,
        "name": row.get("name") or "",
        "slot": row.get("slot"),
        "status": out.get("status"),
        "close_chg_pct": close_chg,
        "close_win": close_win if out.get("status") == "ok" else None,
        "tradable": out.get("tradable"),
        "day_return_pct": out.get("day_return_pct"),
        "discipline_win": (
            (out.get("day_return_pct") or 0) > 0 if out.get("tradable") else None
        ),
        "zone": out.get("zone"),
        "zone_label": out.get("zone_label"),
        "buy_prices": buy_prices,
        "buy_fillable": fillable,
        "ref_close": ref_close,
        "error": out.get("error"),
    }
    return result


def _agg_tickets(tickets: List[Dict[str, Any]]) -> Dict[str, Any]:
    ok = [t for t in tickets if t.get("status") == "ok"]
    close_wins = [t for t in ok if t.get("close_win")]
    tradable = [t for t in ok if t.get("tradable")]
    disc_wins = [t for t in tradable if t.get("discipline_win")]
    return {
        "ticket_count": len(tickets),
        "ok": len(ok),
        "close_wins": len(close_wins),
        "close_win_rate": round(len(close_wins) / len(ok), 3) if ok else None,
        "tradable": len(tradable),
        "discipline_wins": len(disc_wins),
        "discipline_win_rate": round(len(disc_wins) / len(tradable), 3)
        if tradable
        else None,
    }


def run_assistant_practice_backtest(
    signal_date: str,
    *,
    fetcher: Optional[DataFetcherManager] = None,
    require_validation_ok: bool = True,
) -> Dict[str, Any]:
    """对单日次日推荐做 T+1 验证。"""
    bd = (signal_date or "").strip()[:10]
    mp = _md_filename(bd)
    if not mp.is_file():
        raise FileNotFoundError(f"未找到 assistant_practice 归档: {mp.name}")

    text = mp.read_text(encoding="utf-8")
    meta = _load_practice_archive_meta(bd)
    validation = meta.get("validation") if isinstance(meta.get("validation"), dict) else {}
    if require_validation_ok and validation and not validation.get("ok"):
        raise ValueError(
            f"{mp.name} 质检未通过，跳过回测（errors={validation.get('errors')})"
        )

    sig_s = parse_bar_date_from_practice_md(text) or parse_bar_date_from_practice_filename(mp) or bd
    sig_d = datetime.strptime(sig_s, "%Y-%m-%d").date()

    _, reco = split_practice_sections(text)
    reco_text = reco or text

    fetcher = fetcher or DataFetcherManager()
    codes = extract_assistant_reco_codes(reco_text)
    probe = codes[0] if codes else "600519"
    eval_d = resolve_eval_trade_date(sig_d, fetcher=fetcher, probe_code=probe)
    if eval_d is None:
        raise RuntimeError(f"无法解析 {sig_s} 的下一交易日")

    latest = latest_closed_bar_date()
    pending, pending_reason = is_eval_pending(eval_d, latest_closed=latest)

    directions_out: List[Dict[str, Any]] = []
    all_tickets: List[Dict[str, Any]] = []

    for block in split_reco_direction_blocks(reco_text):
        title = extract_direction_title(block)
        play = _parse_play_type(title)
        dir_tickets: List[Dict[str, Any]] = []
        for row in extract_ticket_segments(block):
            ticket_result = {
                "direction": title[:40],
                "play_type": play,
                **_backtest_one_ticket(
                    row,
                    signal_date=sig_d,
                    eval_date=eval_d,
                    fetcher=fetcher,
                ),
            }
            dir_tickets.append(ticket_result)
            all_tickets.append(ticket_result)
        directions_out.append(
            {
                "direction": title[:60],
                "play_type": play,
                "tickets": dir_tickets,
                "summary": _agg_tickets(dir_tickets),
            }
        )

    payload: Dict[str, Any] = {
        "kind": "assistant_practice",
        "signal_date": sig_s,
        "eval_date": eval_d.isoformat(),
        "report_file": mp.name,
        "archive_validation_ok": validation.get("ok") if validation else None,
        "pending": pending,
        "pending_reason": pending_reason if pending else "",
        "codes": codes,
        "directions": directions_out,
        "tickets": all_tickets,
        "summary": _agg_tickets(all_tickets) if not pending else {},
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }

    if pending:
        payload["summary"] = {
            "pending": True,
            "ticket_count": len(all_tickets),
        }
    else:
        by_play: Dict[str, List[Dict[str, Any]]] = {}
        for d in directions_out:
            pt = d.get("play_type") or "未知"
            by_play.setdefault(pt, []).extend(d.get("tickets") or [])
        payload["by_play_type"] = {
            k: _agg_tickets(v) for k, v in by_play.items()
        }

    md = _format_practice_backtest_md(payload)
    save_backtest_artifacts("practice", sig_s, payload, markdown=md)
    return payload


def run_all_practice_backtests(
    *,
    only_pending: bool = False,
    require_validation_ok: bool = True,
) -> List[Dict[str, Any]]:
    from src.services.assistant_backtest_common import (
        list_signal_dates_from_glob,
        load_backtest_json,
    )

    results: List[Dict[str, Any]] = []
    for sig in list_signal_dates_from_glob("assistant_practice_*.md"):
        if only_pending:
            prev = load_backtest_json("practice", sig)
            if prev and not prev.get("pending"):
                continue
        try:
            results.append(
                run_assistant_practice_backtest(
                    sig,
                    require_validation_ok=require_validation_ok,
                )
            )
        except ValueError as exc:
            results.append({"signal_date": sig, "skipped": str(exc)})
        except Exception as exc:
            results.append({"signal_date": sig, "error": str(exc)})
    return results


def _format_practice_backtest_md(payload: Dict[str, Any]) -> str:
    sig = payload.get("signal_date") or ""
    ev = payload.get("eval_date") or ""
    lines = [
        f"# 次日推荐回测（信号日 {sig} → 验证日 {ev}）",
        "",
        f"> 生成：{payload.get('generated_at')}  |  来源：`{payload.get('report_file')}`",
        "",
    ]
    if payload.get("pending"):
        lines.append(f"**状态：待验证** — {payload.get('pending_reason')}")
        lines.append("")
        lines.append(f"已解析 **{len(payload.get('tickets') or [])}** 只推荐票，收盘后自动填胜率。")
        for t in payload.get("tickets") or []:
            lines.append(f"- {t.get('code')} {t.get('name')}（{t.get('play_type')}）")
        return "\n".join(lines)

    sm = payload.get("summary") or {}
    lines.extend(
        [
            "## 汇总",
            f"- 可验证：{sm.get('ok')}/{sm.get('ticket_count')} 只",
            f"- **收盘胜率**：{sm.get('close_wins')}/{sm.get('ok')} "
            f"（{sm.get('close_win_rate')}）",
            f"- **纪律胜率**：{sm.get('discipline_wins')}/{sm.get('tradable')} "
            f"（{sm.get('discipline_win_rate')}）",
            "",
            "## 分方向",
        ]
    )
    for d in payload.get("directions") or []:
        ds = d.get("summary") or {}
        lines.append(f"### {d.get('direction')}")
        lines.append(
            f"- 收盘胜率 {ds.get('close_win_rate')}（{ds.get('close_wins')}/{ds.get('ok')}）"
        )
        for t in d.get("tickets") or []:
            mark = "✓" if t.get("close_win") else "✗"
            lines.append(
                f"  - {mark} {t.get('code')} {t.get('name')}: "
                f"收盘 {t.get('close_chg_pct')}%"
                f"{', 可成交' if t.get('buy_fillable') else ''}"
            )
        lines.append("")

    by_play = payload.get("by_play_type") or {}
    if by_play:
        lines.append("## 分打法")
        for play, agg in by_play.items():
            lines.append(
                f"- **{play}**：收盘胜率 {agg.get('close_win_rate')} "
                f"（{agg.get('close_wins')}/{agg.get('ok')}）"
            )
    return "\n".join(lines)
