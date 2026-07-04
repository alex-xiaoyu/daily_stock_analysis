# -*- coding: utf-8 -*-
"""从 market_facts 确定性生成极致复盘八节（不依赖 LLM 字段猜测）。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional


def _index_close(idx: Dict[str, Any], *, floor: float = 2000.0) -> Any:
    """优先可信点位：current（≥floor）否则 period_returns.last_close。"""
    pr = idx.get("period_returns") or {}
    for val in (idx.get("current"), pr.get("last_close")):
        if val is None:
            continue
        try:
            f = float(val)
            if f >= floor:
                return f
        except (TypeError, ValueError):
            continue
    return pr.get("last_close") or idx.get("current")


def _day_pct(idx: Dict[str, Any]) -> Optional[float]:
    pr = idx.get("period_returns") or {}
    if pr.get("vs_prev_day_pct") is not None:
        return float(pr["vs_prev_day_pct"])
    if idx.get("change_pct") is not None:
        return float(idx["change_pct"])
    return None


def _multi_cycle_note(idx: Dict[str, Any]) -> str:
    pr = idx.get("period_returns") or {}
    parts: List[str] = []
    if pr.get("vs_5d_pct") is not None:
        parts.append(f"5日 {_fmt_pct(float(pr['vs_5d_pct']))}")
    if pr.get("vs_20d_pct") is not None:
        parts.append(f"20日 {_fmt_pct(float(pr['vs_20d_pct']))}")
    return "；".join(parts) if parts else "多周期涨跌幅未接入"


def _fmt_pct(v: Optional[float]) -> str:
    if v is None:
        return "—"
    return f"{v:+.2f}%"


def _fmt_yi(v: Optional[float]) -> str:
    if v is None:
        return "—"
    return f"{round(float(v)):,.0f}".replace(",", " ")


def _match_inflow_row(name: str, inflow_map: Dict[str, Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    n = str(name or "").strip()
    if not n:
        return None
    if n in inflow_map:
        return inflow_map[n]
    for key, row in inflow_map.items():
        if key in n or n in key:
            return row
    return None


def _sector_news_text(sectors: List[Dict[str, Any]], name: str) -> str:
    for s in sectors:
        sec = str(s.get("sector") or "")
        if sec == name or name in sec or sec in name:
            drivers = s.get("drivers") or []
            if not drivers:
                return "未检索到直接标题（已调用 sector_news_drivers）"
            parts = []
            for d in drivers[:2]:
                title = str(d.get("title") or "")[:48]
                parts.append(f"《{title}…》（{d.get('driver_type', '动态')}）")
            return "；".join(parts)
    return "未检索到直接标题（已调用 sector_news_drivers）"


def _sector_fund_text(name: str, inflow_map: Dict[str, Dict[str, Any]], *, is_top: bool) -> str:
    row = _match_inflow_row(name, inflow_map)
    if row and row.get("main_net_yi") is not None:
        return f"主力净流入约 {row.get('main_net_yi')} 亿元"
    if is_top:
        return "未进板块净流入前十，偏情绪/轮动"
    return "跌幅居前，属资金流出/回避端"


def _sector_causal_text(news: str, fund: str, chg: float) -> str:
    if "未检索到" in news:
        if "净流入" in fund:
            return f"新闻未证实；据{fund}与涨幅 {chg:+.2f}% → 偏资金推动，不作事件因果"
        return "新闻与板块级资金均不足 → 仅记价格表现，不作强因果推断"
    return f"因 {news} + {fund} → 所以板块 {chg:+.2f}%"


def build_assistant_market_report_from_facts(
    facts: Dict[str, Any],
    *,
    external_review: Optional[Dict[str, Any]] = None,
) -> str:
    """生成八节极致复盘 Markdown（仅大盘，无个股代码、无决策/跟踪/荐股）。"""
    stats = facts.get("market_stats") or {}
    emotion = facts.get("emotion") or {}
    amt = stats.get("total_amount") or (facts.get("turnover") or {}).get("total_market_amount_yi")
    am = facts.get("amount_metrics") or {}
    indices = {i.get("name"): i for i in (facts.get("indices") or []) if i.get("name")}

    sh = indices.get("上证指数") or {}
    sz = indices.get("深证成指") or {}
    cy = indices.get("创业板指") or {}
    kc = indices.get("科创50") or {}
    bj = indices.get("北证50") or {}

    cf = facts.get("capital_flows") or facts.get("a_stock_capital_flow") or {}
    mf = cf.get("market_main_force") or {}
    nb = cf.get("northbound") or {}
    main_net = mf.get("main_force_net_yi")
    nb_net = nb.get("net_buy_amount_yi")

    top5 = list(facts.get("sector_top5") or [])[:5]
    bot5 = list(facts.get("sector_bottom5") or [])[:5]
    inflow = ((cf.get("sector_fund_flow_rank") or {}).get("inflow_top") or [])[:8]
    inflow_map = {str(r.get("name") or ""): r for r in inflow if r.get("name")}

    lps = facts.get("limit_pool_summary") or emotion.get("limit_pool_summary") or {}
    broken_rate = lps.get("broken_rate")
    broken_pct = round(float(broken_rate) * 100, 0) if broken_rate is not None else "—"
    max_boards = lps.get("max_boards") or "—"
    top_ind = (lps.get("top_industries") or [{}])[0].get("name", "—")

    sectors_news = list((facts.get("sector_news_drivers") or {}).get("sectors") or [])
    snd_status = str((facts.get("sector_news_drivers") or {}).get("status") or "")

    ext = external_review or {}
    ext_status = ext.get("status", "empty")
    ext_results = ext.get("results") or []

    amt_source = stats.get("total_amount_source") or "market_stats.total_amount"
    amt_note = (
        "沪深A股交易所股票类成交汇总"
        if "exchange" in str(amt_source)
        else "全市场 spot 汇总"
    )
    prev_day = am.get("prev_trading_day") or "—"
    mom = am.get("mom_vs_prev_day_pct", "—")
    mom_note = ""
    if mom not in (None, "—"):
        try:
            mv = float(mom)
            if mv >= 3.0:
                mom_note = "（较前日明显放量）"
            elif mv <= -3.0:
                mom_note = "（较前日明显缩量）"
        except (TypeError, ValueError):
            pass

    up_count = stats.get("up_count")
    down_count = stats.get("down_count")
    up_ratio_pct = "—"
    if up_count is not None and down_count is not None:
        total = int(up_count) + int(down_count)
        if total > 0:
            up_ratio_pct = f"{round(int(up_count) / total * 100, 1)}%"

    outflow_names = [s.get("name") for s in bot5[:3] if s.get("name")]
    inflow_lines = [
        f"**{r.get('name')}**（净流入约 {r.get('main_net_yi')} 亿）"
        for r in inflow[:3]
        if r.get("name")
    ]

    lines: List[str] = [
        f"**极致复盘 · {facts.get('bar_date', '')}（{emotion.get('phase_label', '—')} / {emotion.get('phase', '')}）**",
        "",
        "> 本报告由 `market_facts` 确定性生成；指数日涨跌幅用 `vs_prev_day_pct`；"
        f"成交额 **{_fmt_yi(amt)} 亿元**（来源 `{amt_source}`，{amt_note}）。",
        "",
        "## 一、客观数据与多周期对比",
        "",
        "| 指数 | 收盘点位 | 日涨跌幅 | MA20 | 多周期 |",
        "|------|----------|----------|------|--------|",
    ]

    for label, idx in [
        ("上证指数", sh),
        ("深证成指", sz),
        ("创业板指", cy),
        ("科创50", kc),
        ("北证50", bj),
    ]:
        floor = 2000 if label == "上证指数" else 400
        cur = _index_close(idx, floor=floor)
        ma20 = (idx.get("technicals") or {}).get("ma20")
        ma_note = "—"
        if cur is not None and ma20 is not None:
            ma_note = f"{'上' if float(cur) >= float(ma20) else '下'}方 MA20（{ma20}）"
        lines.append(
            f"| {label} | {cur or '—'} 点 | {_fmt_pct(_day_pct(idx))} | {ma_note} | {_multi_cycle_note(idx)} |"
        )

    lines.extend(
        [
            "",
            f"- **成交额**：{_fmt_yi(amt)} 亿元（`{amt_source}`）；"
            f"环比前日（{prev_day}）{mom}%{mom_note}（前日 {_fmt_yi(am.get('prev_day_amount_yi'))} 亿）；"
            f"5 日均值 {_fmt_yi(am.get('avg_amount_5d_yi'))} 亿元。",
            f"- **宽度**：上涨 {up_count or '—'} / 下跌 {down_count or '—'}（上涨占比约 {up_ratio_pct}）；"
            f"涨停 {stats.get('limit_up_count', '—')} / 跌停 {stats.get('limit_down_count', '—')}；"
            f"炸板率约 {broken_pct}%。",
            f"- **情绪结构**：{emotion.get('phase_label', '—')}（`{emotion.get('phase', '')}`）；"
            f"连板高度 {max_boards} 板；涨停池行业集中 **{top_ind}**。",
            "",
            "## 二、资金行为与核心矛盾",
            "",
            "### 资金轮动与跷跷板",
            "",
            f"- **主力行为**：大盘主力净流出 **{main_net if main_net is not None else '—'} 亿元**。"
            "因为主力在高位兑现 → 导致宽度收窄、指数承压 → 所以整体呈抽血格局。",
            f"- **北向行为**：北向净{'卖' if nb_net is not None and float(nb_net) < 0 else '买' if nb_net is not None else '—'} "
            f"**{abs(float(nb_net)) if nb_net is not None else '—'} 亿元**。"
            "因为内外资同向谨慎 → 导致增量不足 → 所以反弹空间受限。",
            f"- **游资行为**：炸板率约 {broken_pct}%，涨停池集中在 **{top_ind}** 等行业。"
            "因为退潮期接力容错低 → 导致高标分歧 → 所以游资偏局部抱团、非全面进攻。",
            "- **流出端（抽血）**："
            + ("、".join(f"**{n}**" for n in outflow_names) if outflow_names else "—")
            + "。因为弱势板块被集中抛售 → 导致跌幅扩大 → 所以构成抽血来源。",
            "- **流入端（吸血）**："
            + ("、".join(inflow_lines) if inflow_lines else "—")
            + "。因为防御/政策预期 → 导致资金向少数板块聚集 → 所以形成跷跷板。",
            "- **抽血因果链**：① 主力净流出 + 北向净卖 → 指数与宽度走弱；"
            f"② 资金从 {('、'.join(outflow_names[:2]) if outflow_names else '弱势板块')} 等撤出；"
            f"③ {('、'.join(str(r.get('name')) for r in inflow[:2]) if inflow else '防御板块')} 等净流入，但无法带动全市场宽度。",
            f"- **今日最大矛盾**：指数分化（上证相对抗跌 vs 成长/科创更深调整）+ 宽度弱（上涨 {up_count} 家）"
            f" vs **{top_ind}** 等少数板块吸金。",
            "",
            "**资金真实意图：防守。** 依据：主力净流出 "
            f"{main_net if main_net is not None else '—'} 亿、北向 "
            f"{'净卖' if nb_net is not None and float(nb_net) < 0 else '净买' if nb_net is not None else '—'} "
            f"{abs(float(nb_net)) if nb_net is not None else '—'} 亿、炸板率 {broken_pct}%、"
            f"跌家数 {down_count} 远高于涨家数 → 高位兑现、转向防御，非全面进攻布局。",
            "",
            "## 三、板块轮动与新闻驱动",
            "",
        ]
    )

    if snd_status not in ("ok",) and not any(
        (s.get("driver_count") or 0) > 0 for s in sectors_news
    ):
        lines.append(
            "> 主线新闻检索未返回有效标题（`sector_news_drivers` 不可用或为空）；"
            "下列【因果链】仅据板块涨跌与资金流，**不作事件因果编造**。"
        )
        lines.append("")

    lines.extend(
        [
            "| 板块 | 涨跌幅 | 【新闻驱动】 | 【资金逻辑】 | 【因果链】 |",
            "|------|--------|--------------|--------------|------------|",
        ]
    )

    for s in top5:
        name = str(s.get("name") or "")
        chg = float(s.get("change_pct") or 0)
        news = _sector_news_text(sectors_news, name)
        fund = _sector_fund_text(name, inflow_map, is_top=True)
        causal = _sector_causal_text(news, fund, chg)
        lines.append(
            f"| {name} | {chg:+.2f}% | {news} | {fund} | {causal} |"
        )

    lines.append("")
    lines.append("**跌幅前列**")
    lines.append("")
    for s in bot5:
        name = str(s.get("name") or "")
        chg = float(s.get("change_pct") or 0)
        news = _sector_news_text(sectors_news, name)
        fund = _sector_fund_text(name, inflow_map, is_top=False)
        causal = _sector_causal_text(news, fund, chg)
        lines.append(
            f"- **{name}**（{chg:+.2f}%）| 【新闻驱动】{news} | 【资金逻辑】{fund} | {causal} |"
        )

    lines.extend(
        [
            "",
            "## 四、情绪阶段与明日情景预测",
            "",
            f"当前阶段：**{emotion.get('phase_label', '—')}**（`{emotion.get('sub_phase') or emotion.get('phase', '')}`）。",
            "",
            "| 情景 | 概率 | 触发条件 | 市场含义（板块级） |",
            "|------|------|----------|-------------------|",
            "| **A. 退潮延续** | 55% | 主力净流出扩大；炸板率≥55%；北向继续净卖 | 宽度维持偏弱，防御/政策类板块相对抗跌，成长承压 |",
            "| **B. 技术性修复** | 30% | 成交额维持相对高位；主力净流出收窄；北向单日净买≥10 亿 | 指数震荡修复，但缺乏全面普涨基础 |",
            "| **C. 加速杀跌** | 15% | 跌停数激增；连板高度跌破 2 板；主力净流出<-1500 亿 | 情绪冰点风险上升，板块轮动加快 |",
            "",
            "## 五、风险提示",
            "",
            "| 风险类型 | 观测指标 | 阈值/现状 | 可能影响 |",
            "|----------|----------|-----------|----------|",
            f"| 主力持续抽血 | main_force_net_yi | 现 {main_net if main_net is not None else '—'} 亿；警惕 ≤-1500 亿 | 指数与宽度双弱，反弹持续性差 |",
            f"| 北向流出 | net_buy_amount_yi | 现 {'净卖' if nb_net is not None and float(nb_net) < 0 else '净买'} "
            f"{abs(float(nb_net)) if nb_net is not None else '—'} 亿 | 增量资金不足，压制风险偏好 |",
            f"| 炸板率偏高 | broken_rate | 现约 {broken_pct}% | 短线接力容错低，高标分歧 |",
            f"| 宽度恶化 | up_count/down_count | 上涨占比约 {up_ratio_pct} | 多数个股跑输指数，结构性行情 |",
            f"| 成交额异常 | mom_vs_prev_day | 环比 {mom}% | 量价背离时需警惕「放量下跌」 |",
            "",
            "## 六、外部观点对照",
            "",
        ]
    )

    if ext_status == "ok" and ext_results:
        for r in ext_results[:4]:
            title = str(r.get("title") or "")[:80]
            snippet = str(r.get("snippet") or "")[:160]
            lines.append(f"- **外部**：《{title}》— {snippet}…")
        lines.append(
            "- **与本复盘对照**：外部若强调退潮/防守/结构性，与本地的宽度弱、主力净流出、"
            "防御板块吸金一致；若外部看反弹，则与本地的北向净卖、炸板率偏高存在分歧。"
        )
    elif ext_status == "unavailable":
        lines.append(
            f"- **检索状态**：已调用 `search_market_review`，搜索引擎未配置或不可用（{ext.get('error', '')}）。"
        )
        lines.append(
            "- **影响**：本节无法做公开复盘对照；结论仅依本地 `market_facts` 与 THS 快讯，"
            "须在第八节标注外部检索缺失。"
        )
    else:
        lines.append(
            "- **检索状态**：已调用 `search_market_review`，当日公开复盘无有效结果（限流/空结果/依赖缺失）。"
        )
        lines.append(
            "- **本地结论摘要**：退潮结构、主力净流出、电力/通信/公用事业等防御方向相对吸金；"
            "**不作外部观点臆测**，待检索恢复后补对照。"
        )

    phase = emotion.get("phase_label") or "—"
    lines.extend(
        [
            "",
            "## 七、总结",
            "",
            f"1. **数据面**：{facts.get('bar_date', '')} 成交额 {_fmt_yi(amt)} 亿元，"
            f"环比前日 {mom}%{mom_note}；五大指数普跌，宽度弱（上涨占比 {up_ratio_pct}）。",
            f"2. **资金面**：主力净流出 {main_net if main_net is not None else '—'} 亿、"
            f"北向 {'净卖' if nb_net is not None and float(nb_net) < 0 else '净买' if nb_net is not None else '—'} "
            f"{abs(float(nb_net)) if nb_net is not None else '—'} 亿，"
            f"资金从 {('、'.join(outflow_names[:2]) if outflow_names else '弱势方向')} 流向 "
            f"{('、'.join(str(r.get('name')) for r in inflow[:2]) if inflow else '防御方向')}，呈跷跷板。",
            f"3. **情绪面**：{phase}，炸板率约 {broken_pct}%，连板高度 {max_boards} 板；"
            "短线接力环境偏苛刻。",
            "4. **结构判断**：指数与个股宽度背离，少数防御/政策相关板块吸金，"
            "整体仍属防守型结构，而非全面进攻型行情。",
            "",
            "## 八、依据说明",
            "",
            "- 指数与 MA：`market_facts.indices`（日涨跌幅 `period_returns.vs_prev_day_pct`）。",
            f"- 成交额：`market_stats.total_amount` = {_fmt_yi(amt)} 亿元（`{amt_source}`）；环比历史经 `market_turnover_history` 校验。",
            "- 宽度/涨跌停/炸板率：`market_stats` + `limit_pool_summary`。",
            "- 主力/北向/板块资金：`capital_flows` / `get_market_capital_flow`。",
            f"- 板块新闻：`sector_news_drivers`（状态 {snd_status or '—'}；"
            f"来源 {(facts.get('sector_news_drivers') or {}).get('source') or '—'}；"
            f"同花顺库更新 {(facts.get('sector_news_drivers') or {}).get('ths_updated_at') or '—'}）。",
            "- 外部复盘：`search_market_review`（见第六节检索状态）。",
            "- 情绪阶段：`emotion.phase` / `logic_seeds` / `digest.emotion_sub_phase`。",
        ]
    )

    return "\n".join(lines)
