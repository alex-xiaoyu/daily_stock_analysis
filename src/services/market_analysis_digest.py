# -*- coding: utf-8 -*-
"""大盘分析预计算 digest：供 market_facts / 助手极致模板使用（先算后写）。"""

from __future__ import annotations

import logging
import os
from collections import Counter
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# 东财指数 symbol（与 daily_picks_fetch 一致）
_INDEX_EM_SYMBOL: Dict[str, str] = {
    "000001": "sh000001",
    "399001": "sz399001",
    "399006": "sz399006",
    "000688": "sh000688",
    "899050": "bj899050",
}


def _safe_float(val: Any, default: Optional[float] = None) -> Optional[float]:
    try:
        if val is None:
            return default
        return float(val)
    except (TypeError, ValueError):
        return default


def _pct_change(from_v: float, to_v: float) -> Optional[float]:
    if from_v <= 0:
        return None
    return round((to_v / from_v - 1.0) * 100.0, 2)


def _ma(values: List[float], n: int) -> Optional[float]:
    if len(values) < n:
        return None
    return round(sum(values[-n:]) / n, 2)


def compute_index_snapshot(
    code: str,
    *,
    days: int = 90,
) -> Dict[str, Any]:
    """指数多周期涨跌 + MA + 简易支撑压力（一次拉日线）。"""
    from src.core.cn_index_codes import is_plausible_index_close

    em = _INDEX_EM_SYMBOL.get(code)
    if not em:
        return {"code": code, "status": "unsupported"}

    if os.getenv("A_STOCK_DATA_ENABLED", "true").lower() != "false":
        try:
            from data_provider.data_fetcher import get_a_stock_data_client

            snap = get_a_stock_data_client().get_index_ma(code)
            if snap.get("status") == "ok":
                close = _safe_float(snap.get("close"))
                if close is not None and is_plausible_index_close(close):
                    ma5 = _safe_float(snap.get("ma5"))
                    ma10 = _safe_float(snap.get("ma10"))
                    ma20 = _safe_float(snap.get("ma20"))
                    ma60 = _safe_float(snap.get("ma60"))
                    arrangement = "unknown"
                    if ma5 is not None and ma10 is not None and ma20 is not None:
                        if ma5 > ma10 > ma20:
                            arrangement = "多头排列"
                        elif ma5 < ma10 < ma20:
                            arrangement = "空头排列"
                        else:
                            arrangement = "纠缠/切换"
                    return {
                        "code": code,
                        "em_symbol": em,
                        "status": "ok",
                        "last_close": round(close, 2),
                        "bars": snap.get("bars"),
                        "vs_prev_day_pct": None,
                        "vs_5d_pct": None,
                        "vs_10d_pct": None,
                        "vs_20d_pct": None,
                        "ma5": ma5,
                        "ma10": ma10,
                        "ma20": ma20,
                        "ma60": ma60,
                        "ma_arrangement": arrangement,
                        "support_20d": None,
                        "pressure_20d": None,
                        "price_vs_ma20_pct": round((close / ma20 - 1) * 100, 2)
                        if ma20 and ma20 > 0
                        else None,
                        "source": snap.get("source") or "a_stock_data.baidu_kline",
                    }
        except Exception as exc:
            logger.debug("[Digest] a-stock 指数 %s 失败，fallback 日线: %s", code, exc)

    try:
        from src.services.daily_picks_fetch import fetch_index_daily_df

        df = fetch_index_daily_df(em, days=days)
    except Exception as exc:
        logger.debug("[Digest] 指数日线 %s 失败: %s", em, exc)
        return {"code": code, "em_symbol": em, "status": "fetch_failed"}

    if df is None or df.empty or len(df) < 2:
        return {"code": code, "em_symbol": em, "status": "empty"}

    closes = df["close"].astype(float).tolist()
    last = closes[-1]
    if not is_plausible_index_close(last):
        return {
            "code": code,
            "em_symbol": em,
            "status": "suspect",
            "error": f"日线收盘 {last} 疑似个股误匹配",
        }

    def _ret(offset: int) -> Optional[float]:
        if len(closes) <= offset:
            return None
        return _pct_change(closes[-1 - offset], last)

    ma5 = _ma(closes, 5)
    ma10 = _ma(closes, 10)
    ma20 = _ma(closes, 20)
    ma60 = _ma(closes, 60)
    arrangement = "unknown"
    if ma5 is not None and ma10 is not None and ma20 is not None:
        if ma5 > ma10 > ma20:
            arrangement = "多头排列"
        elif ma5 < ma10 < ma20:
            arrangement = "空头排列"
        else:
            arrangement = "纠缠/切换"

    win20 = closes[-20:] if len(closes) >= 20 else closes
    support_20 = round(min(win20), 2)
    pressure_20 = round(max(win20), 2)

    return {
        "code": code,
        "em_symbol": em,
        "status": "ok",
        "last_close": round(last, 2),
        "bars": len(closes),
        "vs_prev_day_pct": _ret(1),
        "vs_5d_pct": _ret(min(5, len(closes) - 1)),
        "vs_10d_pct": _ret(min(10, len(closes) - 1)),
        "vs_20d_pct": _ret(min(20, len(closes) - 1)),
        "ma5": ma5,
        "ma10": ma10,
        "ma20": ma20,
        "ma60": ma60,
        "ma_arrangement": arrangement,
        "support_20d": support_20,
        "pressure_20d": pressure_20,
        "price_vs_ma20_pct": round((last / ma20 - 1) * 100, 2) if ma20 and ma20 > 0 else None,
    }


def compute_index_period_returns(code: str, *, days: int = 35) -> Dict[str, Any]:
    """向后兼容：仅返回涨跌部分。"""
    snap = compute_index_snapshot(code, days=days)
    if snap.get("status") != "ok":
        return snap
    return {
        k: snap[k]
        for k in (
            "code",
            "em_symbol",
            "status",
            "last_close",
            "bars",
            "vs_prev_day_pct",
            "vs_5d_pct",
            "vs_10d_pct",
            "vs_20d_pct",
        )
        if k in snap
    }


def enrich_indices_with_returns(indices: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """为每条指数附加 period_returns + technicals（一次日线拉取）。"""
    enriched: List[Dict[str, Any]] = []
    for row in indices:
        item = dict(row)
        code = str(item.get("code") or "")
        if item.get("status") != "ok" and item.get("current") is None:
            item["period_returns"] = {"status": "skipped"}
            item["technicals"] = {"status": "skipped"}
            enriched.append(item)
            continue
        snap = compute_index_snapshot(code)
        item["period_returns"] = {
            k: snap.get(k)
            for k in (
                "status",
                "code",
                "em_symbol",
                "last_close",
                "bars",
                "vs_prev_day_pct",
                "vs_5d_pct",
                "vs_10d_pct",
                "vs_20d_pct",
            )
        }
        item["technicals"] = {
            "ma5": snap.get("ma5"),
            "ma10": snap.get("ma10"),
            "ma20": snap.get("ma20"),
            "ma60": snap.get("ma60"),
            "ma_arrangement": snap.get("ma_arrangement"),
            "support_20d": snap.get("support_20d"),
            "pressure_20d": snap.get("pressure_20d"),
            "price_vs_ma20_pct": snap.get("price_vs_ma20_pct"),
            "status": snap.get("status"),
        }
        vs_day = (item.get("period_returns") or {}).get("vs_prev_day_pct")
        if vs_day is not None and snap.get("status") == "ok":
            item["change_pct"] = vs_day
            item["change_pct_source"] = "period_returns.vs_prev_day_pct"
        enriched.append(item)
    return enriched


def compute_limit_up_premium(
    bar_date: str,
    today_rows: List[Dict[str, Any]],
    prev_cache: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """昨日涨停股今日平均涨跌幅（涨停溢价近似）。"""
    if not prev_cache:
        return {"status": "no_prev_cache"}
    prev_date = str(prev_cache.get("bar_date") or "")
    prev_pool = list(prev_cache.get("limit_up_pool") or [])
    if not prev_pool:
        return {"status": "empty_prev_pool", "prev_date": prev_date}

    def _digits(c: str) -> str:
        d = "".join(ch for ch in str(c or "") if ch.isdigit())
        return d[-6:].zfill(6) if d else ""

    today_map = {_digits(r.get("code")): r for r in today_rows}
    premiums: List[float] = []
    for pr in prev_pool:
        code = _digits(pr.get("code"))
        tr = today_map.get(code)
        if not tr:
            continue
        try:
            premiums.append(float(tr.get("change_pct") or 0))
        except (TypeError, ValueError):
            continue

    if not premiums:
        return {
            "status": "no_overlap",
            "prev_date": prev_date,
            "prev_limit_up_count": len(prev_pool),
        }

    avg_p = round(sum(premiums) / len(premiums), 2)
    pos = sum(1 for p in premiums if p > 0)
    return {
        "status": "ok",
        "prev_date": prev_date,
        "prev_limit_up_count": len(prev_pool),
        "matched_count": len(premiums),
        "avg_change_pct_next_day": avg_p,
        "positive_ratio": round(pos / len(premiums), 3),
        "interpretation_hint": "均值越低通常表示涨停溢价走弱/退潮压力越大",
    }


def build_logic_seeds(
    *,
    stats: Dict[str, Any],
    emotion_dict: Dict[str, Any],
    limit_summary: Dict[str, Any],
    amount_metrics: Dict[str, Any],
    sector_top5: List[Dict[str, Any]],
    sector_bottom5: List[Dict[str, Any]],
    capital_flows: Dict[str, Any],
) -> List[str]:
    """程序生成的因果线索（供模型展开，非结论）。"""
    seeds: List[str] = []
    up = int(stats.get("up_count", 0))
    down = int(stats.get("down_count", 0))
    br = limit_summary.get("broken_rate")
    phase = emotion_dict.get("phase_label") or emotion_dict.get("phase")
    sub = emotion_dict.get("sub_phase") or ""

    if down > up:
        seeds.append(
            f"【线索】下跌家数({down})>上涨({up})，宽度偏弱，宜先假设防守/高低切换而非普涨接力。"
        )
    if br is not None and float(br) >= 0.45:
        seeds.append(
            f"【线索】炸板率约{float(br)*100:.1f}%，短线接力容错率低，高标分歧概率上升。"
        )

    north = (capital_flows.get("northbound") or {})
    if north.get("status") == "ok" and north.get("net_buy_amount_yi") is not None:
        nb = north["net_buy_amount_yi"]
        direction = "净流入" if nb > 0 else "净流出"
        seeds.append(f"【线索】北向当日净买约{nb}亿元({direction})，可与指数涨跌对照看外资态度。")

    main = (capital_flows.get("market_main_force") or {})
    if main.get("status") == "ok" and main.get("main_force_net_yi") is not None:
        seeds.append(
            f"【线索】东财大盘主力净流入约{main['main_force_net_yi']}亿元，"
            f"净占比{main.get('main_force_net_ratio_pct')}%。"
        )

    if sector_top5 and sector_bottom5:
        t0 = sector_top5[0].get("name", "")
        b0 = sector_bottom5[0].get("name", "")
        seeds.append(f"【线索】行业涨幅第一「{t0}」、跌幅第一「{b0}」，可围绕二者写资金切换因果。")

    seeds.append(f"【线索】情绪程序判定：{phase}/{sub}，仓位纪律见 emotion.position_advice。")
    mom = amount_metrics.get("mom_vs_prev_day_pct")
    if mom is not None:
        seeds.append(f"【线索】成交额环比前一日约{mom:+.2f}%，需结合指数涨跌判断放量下跌还是放量上涨。")
    return seeds


def build_capital_rotation_seeds(
    *,
    sector_top5: List[Dict[str, Any]],
    sector_bottom5: List[Dict[str, Any]],
    capital_flows: Dict[str, Any],
    hot_stocks: Optional[List[Dict[str, Any]]] = None,
    board_ladder: Optional[Dict[str, Any]] = None,
) -> List[str]:
    """资金轮动/跷跷板程序线索（供模型展开为【资金流动推断】）。"""
    seeds: List[str] = []
    rank = capital_flows.get("sector_fund_flow_rank") or {}
    in_top = list(rank.get("inflow_top") or []) if rank.get("status") == "ok" else []
    in_bottom = list(rank.get("inflow_bottom") or []) if rank.get("status") == "ok" else []

    if in_top:
        names = "、".join(str(x.get("name") or "") for x in in_top[:3] if x.get("name"))
        nets = [
            f"{x.get('name')}({x.get('main_net_yi')}亿)"
            for x in in_top[:3]
            if x.get("name") and x.get("main_net_yi") is not None
        ]
        if names:
            seeds.append(f"【资金线索】行业主力净流入前列：{names}。")
        if nets:
            seeds.append(f"【资金线索】净流入规模：{'；'.join(nets)}。")
    if in_bottom:
        names = "、".join(str(x.get("name") or "") for x in in_bottom[:3] if x.get("name"))
        if names:
            seeds.append(f"【资金线索】行业主力净流出/末尾：{names}，可能是抽血来源或弃疗方向。")

    if sector_top5 and sector_bottom5:
        t_names = [str(s.get("name") or "") for s in sector_top5[:3]]
        b_names = [str(s.get("name") or "") for s in sector_bottom5[:3]]
        t_chg = sector_top5[0].get("change_pct")
        b_chg = sector_bottom5[0].get("change_pct")
        seeds.append(
            f"【跷跷板线索】涨幅前列「{'、'.join(t_names)}」vs 跌幅前列「{'、'.join(b_names)}」"
            f"（首强{t_chg}%/首弱{b_chg}%），须分析是否存量切换。"
        )

    conc = (board_ladder or {}).get("industry_limit_concentration") or []
    if conc:
        top_ind = conc[0]
        seeds.append(
            f"【游资线索】涨停池行业集中：{top_ind.get('name')}({top_ind.get('limit_up_count')}只)，"
            "资金可能在主线内抱团。"
        )

    hot = list(hot_stocks or [])
    big_drop = [
        h for h in hot
        if _safe_float(h.get("change_pct"), 0.0) is not None
        and float(h.get("change_pct") or 0) <= -5.0
    ]
    big_up = [
        h for h in hot
        if _safe_float(h.get("change_pct"), 0.0) is not None
        and float(h.get("change_pct") or 0) >= 5.0
    ]
    if big_drop and (sector_top5 or in_top):
        victims = "、".join(
            f"{h.get('name')}({h.get('change_pct')}%)" for h in big_drop[:3] if h.get("name")
        )
        inflow_hint = ""
        if sector_top5:
            inflow_hint = str(sector_top5[0].get("name") or "")
        elif in_top:
            inflow_hint = str(in_top[0].get("name") or "")
        if victims and inflow_hint:
            seeds.append(
                f"【抽血推断候选】热榜大跌 {victims} vs 当日强势方向「{inflow_hint}」"
                "——须检验是否高位/old主线资金被抽走（输出时标【资金流动推断】）。"
            )
    if big_up and big_drop:
        seeds.append(
            "【人气分化】同花顺/东财热榜同时出现大涨与大跌，典型存量博弈/跷跷板环境。"
        )

    if not seeds:
        seeds.append(
            "【资金线索】板块资金流排名缺失，须用 sector_top5/bottom5 + 热榜涨跌 + 涨停行业自行推断轮动。"
        )
    return seeds


def compute_amount_metrics(
    bar_date: str,
    today_amount_yi: float,
    history: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """成交额：环比、近 N 日均值对比。"""
    hist = [h for h in history if h.get("bar_date") != bar_date]
    hist_sorted = sorted(hist, key=lambda x: str(x.get("bar_date") or ""))
    prev = hist_sorted[-1] if hist_sorted else None
    prev_yi = _safe_float(prev.get("total_amount_yi")) if prev else None
    mom_pct = None
    if prev_yi and prev_yi > 0:
        mom_pct = round((today_amount_yi / prev_yi - 1.0) * 100.0, 2)

    recent = [_safe_float(h.get("total_amount_yi")) for h in hist_sorted[-5:]]
    recent = [x for x in recent if x is not None and x > 0]
    avg5 = round(sum(recent) / len(recent), 0) if recent else None
    vs_avg5_pct = None
    if avg5 and avg5 > 0:
        vs_avg5_pct = round((today_amount_yi / avg5 - 1.0) * 100.0, 2)

    return {
        "today_total_amount_yi": round(today_amount_yi, 0),
        "prev_trading_day": prev.get("bar_date") if prev else None,
        "prev_day_amount_yi": prev_yi,
        "mom_vs_prev_day_pct": mom_pct,
        "avg_amount_5d_yi": avg5,
        "vs_avg_5d_pct": vs_avg5_pct,
        "history_days": len(history),
        "yoy_note": "同比需去年同日数据，当前未接入则勿编造",
    }


def build_board_ladder(limit_rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """连板梯队与行业集中度。"""
    by_board: Dict[int, List[Dict[str, Any]]] = {}
    for r in limit_rows:
        b = int(r.get("consecutive_boards") or 0)
        if b <= 0:
            continue
        by_board.setdefault(b, []).append(
            {
                "code": r.get("code"),
                "name": r.get("name"),
                "industry": r.get("industry"),
                "break_count": r.get("break_count"),
            }
        )
    ladder = []
    for b in sorted(by_board.keys(), reverse=True):
        ladder.append({"boards": b, "count": len(by_board[b]), "stocks": by_board[b][:6]})
    ind_counter: Counter[str] = Counter()
    for r in limit_rows:
        ind = str(r.get("industry") or "").strip() or "未知"
        ind_counter[ind] += 1
    top_ind = [{"name": n, "limit_up_count": c} for n, c in ind_counter.most_common(8)]
    return {"ladder": ladder, "industry_limit_concentration": top_ind}


def enrich_sectors(
    sectors: List[Dict[str, Any]],
    limit_rows: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """板块条目附加涨停家数（从涨停池行业聚合）。"""
    ind_counter: Counter[str] = Counter()
    for r in limit_rows:
        ind = str(r.get("industry") or "").strip()
        if ind:
            ind_counter[ind] += 1
    out: List[Dict[str, Any]] = []
    for s in sectors:
        row = dict(s)
        name = str(row.get("name") or "")
        # 行业名可能不完全一致，做子串弱匹配
        zt = 0
        for ind, cnt in ind_counter.items():
            if name in ind or ind in name:
                zt = max(zt, cnt)
        row["limit_up_count_in_pool"] = zt
        out.append(row)
    return out


def refine_emotion_sub_phase(
    phase: str,
    *,
    limit_up: int,
    limit_down: int,
    up_ratio: Optional[float],
    broken_rate: Optional[float],
    max_boards: int,
) -> str:
    """情绪子阶段（规则判定，供 LLM 引用而非臆造）。"""
    br = float(broken_rate) if broken_rate is not None else None
    ur = float(up_ratio) if up_ratio is not None else 0.5

    if phase == "divergence":
        if limit_down >= 40 and ur < 0.35:
            return "退潮中期"
        if br is not None and br >= 0.45:
            return "退潮初期"
        return "退潮"
    if phase == "climax":
        if br is not None and br >= 0.5 and limit_up > 80:
            return "高潮后期"
        if max_boards >= 5:
            return "高潮中期"
        return "高潮初期"
    if phase == "startup":
        if limit_up >= 100:
            return "主升后期"
        if limit_up >= 80:
            return "主升中期"
        return "发酵初期"
    if phase == "ice_chaos":
        return "冰点/回暖"
    return "震荡/中性"


def compute_missing_fields(
    *,
    indices: List[Dict[str, Any]],
    amount_metrics: Dict[str, Any],
    capital_flows: Dict[str, Any],
    limit_premium: Dict[str, Any],
    sector_news_drivers: Optional[Dict[str, Any]] = None,
    index_returns_ok: bool,
    index_technicals_ok: bool,
) -> List[str]:
    missing: List[str] = []
    if not index_returns_ok:
        missing.append("index_vs_5d_10d_20d_pct")
    if not index_technicals_ok:
        missing.append("index_ma5_10_20_60")
    if amount_metrics.get("mom_vs_prev_day_pct") is None:
        missing.append("amount_mom_vs_prev_day")
    if (capital_flows.get("northbound") or {}).get("status") != "ok":
        missing.append("northbound_flow")
    if (capital_flows.get("market_main_force") or {}).get("status") != "ok":
        missing.append("main_force_net")
    main = capital_flows.get("market_main_force") or {}
    if main.get("status") == "ok" and main.get("retail_small_net_yi") is None:
        missing.append("retail_flow")
    if (capital_flows.get("sector_fund_flow_rank") or {}).get("status") != "ok":
        missing.append("sector_fund_flow_rank")
    if limit_premium.get("status") != "ok":
        missing.append("limit_up_premium_rate_vs_prev_day")
    snd = sector_news_drivers or {}
    if snd.get("status") not in ("ok",) or not any(
        (b.get("driver_count") or 0) > 0 for b in (snd.get("sectors") or [])
    ):
        missing.append("sector_news_drivers")
    missing.append("amount_yoy_same_day")
    return missing


def build_market_digest(
    *,
    bar_date: str,
    cache: Dict[str, Any],
    indices: List[Dict[str, Any]],
    amount_history: List[Dict[str, Any]],
    emotion_dict: Dict[str, Any],
    limit_summary: Dict[str, Any],
    limit_rows: List[Dict[str, Any]],
    sector_top5: List[Dict[str, Any]],
    sector_bottom5: List[Dict[str, Any]],
    prev_cache: Optional[Dict[str, Any]] = None,
    skip_network: bool = False,
) -> Dict[str, Any]:
    """组装 digest 块，合并进 market_facts。"""
    stats = dict(cache.get("market_stats") or {})
    today_amt = _safe_float(stats.get("total_amount"), 0.0) or 0.0

    if skip_network:
        indices_enriched = [
            {
                **dict(row),
                "period_returns": {"status": "skipped", "reason": "cache_only"},
                "technicals": {"status": "skipped", "reason": "cache_only"},
            }
            for row in indices
        ]
        returns_ok = False
    else:
        indices_enriched = enrich_indices_with_returns(indices)
        returns_ok = any(
            (row.get("period_returns") or {}).get("status") == "ok" for row in indices_enriched
        )

    amount_metrics = compute_amount_metrics(bar_date, today_amt, amount_history)
    ladder = build_board_ladder(limit_rows)
    top5 = enrich_sectors(sector_top5, limit_rows)
    bottom5 = enrich_sectors(sector_bottom5, limit_rows)

    phase = str(emotion_dict.get("phase") or "")
    br = limit_summary.get("broken_rate")
    participants = int(stats.get("up_count", 0)) + int(stats.get("down_count", 0))
    up_ratio = int(stats.get("up_count", 0)) / participants if participants else None
    sub_phase = refine_emotion_sub_phase(
        phase,
        limit_up=int(stats.get("limit_up_count", 0)),
        limit_down=int(stats.get("limit_down_count", 0)),
        up_ratio=up_ratio,
        broken_rate=br,
        max_boards=int(limit_summary.get("max_boards") or 0),
    )
    emotion_dict = {**emotion_dict, "sub_phase": sub_phase}

    if skip_network:
        capital_flows = {"status": "skipped", "reason": "cache_only"}
    else:
        try:
            from src.services.market_capital_flow_fetch import build_capital_flows_package

            capital_flows = build_capital_flows_package(bar_date)
        except Exception as exc:
            logger.warning("[Digest] 资金流抓取失败: %s", exc)
            capital_flows = {"status": "fetch_failed", "error": str(exc)}

    limit_premium = compute_limit_up_premium(bar_date, limit_rows, prev_cache)
    technicals_ok = any(
        (row.get("technicals") or {}).get("ma20") is not None for row in indices_enriched
    )

    logic_seeds = build_logic_seeds(
        stats=stats,
        emotion_dict=emotion_dict,
        limit_summary=limit_summary,
        amount_metrics=amount_metrics,
        sector_top5=top5,
        sector_bottom5=bottom5,
        capital_flows=capital_flows,
    )

    sector_news_drivers: Dict[str, Any] = {"status": "skipped"}
    try:
        if not skip_network and os.getenv("A_STOCK_DATA_ENABLED", "true").lower() != "false":
            try:
                from data_provider.data_fetcher import get_a_stock_data_client

                sector_news_drivers = get_a_stock_data_client().get_sector_news_drivers(
                    bar_date,
                    top_n=5,
                    sectors=list(top5) + list(bottom5),
                )
            except Exception as exc:
                logger.warning("[Digest] a-stock sector_news 失败: %s", exc)

        if sector_news_drivers.get("status") != "ok":
            from src.services.ths_realtime_news_store import build_sector_news_drivers

            sector_news_drivers = build_sector_news_drivers(
                list(top5) + list(bottom5),
                days=3,
                max_per_sector=5,
            )
            if sector_news_drivers.get("status") == "ok":
                sector_news_drivers.setdefault("fallback_from", "ths_realtime_news")

        for block in sector_news_drivers.get("sectors") or []:
            for d in (block.get("drivers") or [])[:2]:
                title = d.get("title")
                if title:
                    logic_seeds.append(
                        f"【新闻线索·{block.get('sector')}】[{d.get('driver_type')}] {title}"
                    )
    except Exception as exc:
        logger.warning("[Digest] sector_news_drivers 失败: %s", exc)
        sector_news_drivers = {"status": "fetch_failed", "error": str(exc)}

    capital_rotation_seeds = build_capital_rotation_seeds(
        sector_top5=top5,
        sector_bottom5=bottom5,
        capital_flows=capital_flows,
        hot_stocks=list(cache.get("hot_stocks") or []),
        board_ladder=ladder,
    )
    logic_seeds = logic_seeds + capital_rotation_seeds

    missing = compute_missing_fields(
        indices=indices_enriched,
        amount_metrics=amount_metrics,
        capital_flows=capital_flows,
        limit_premium=limit_premium,
        sector_news_drivers=sector_news_drivers,
        index_returns_ok=returns_ok,
        index_technicals_ok=technicals_ok,
    )

    return {
        "digest_version": 3,
        "bar_date": bar_date,
        "indices_with_returns": indices_enriched,
        "amount_metrics": amount_metrics,
        "board_ladder": ladder,
        "sector_top5_enriched": top5,
        "sector_bottom5_enriched": bottom5,
        "emotion_sub_phase": sub_phase,
        "capital_flows": capital_flows,
        "limit_up_premium": limit_premium,
        "sector_news_drivers": sector_news_drivers,
        "capital_rotation_seeds": capital_rotation_seeds,
        "logic_seeds": logic_seeds,
        "missing_fields": missing,
        "data_sources": [
            f"data/short_term_market/{bar_date}.json",
            "live_indices",
            "index_daily_em",
            "akshare_hsgt",
            "akshare_market_fund_flow",
            "akshare_sector_fund_flow_rank",
            "ths_realtime_news",
        ],
    }
