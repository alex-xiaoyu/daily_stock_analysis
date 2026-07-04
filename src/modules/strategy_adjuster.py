# -*- coding: utf-8 -*-
"""
Phase 3.1：根据知识库 + 历史胜率动态调整短线推荐参数。

所有调整可解释、落盘到 knowledge/strategy_knowledge.json（active_strategy / adjustment_history）。
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from src.modules.knowledge_manager import KnowledgeManager
from src.services.short_term_trading_framework import max_recommendations_for_mode

logger = logging.getLogger(__name__)

_REPO = Path(__file__).resolve().parents[2]
_WINRATE_HISTORY = _REPO / "data" / "winrate_compare_history.json"
ADJUSTMENT_HISTORY_PATH = _REPO / "knowledge" / "adjustment_history.json"

# 可扩展规则表（与知识库 lesson.rule 叠加）
RULES: Dict[str, Any] = {
    "max_relay_in_pool": {
        "base_by_mode": {
            "empty_or_minimal": 0,
            "light_only": 3,
            "full": 5,
        },
        "if_winrate_below": {
            "type_keywords": ("接力", "relay"),
            "threshold": 0.45,
            "lookback_lessons": 5,
            "adjust_delta": -2,
            "floor": 0,
        },
    },
    "prefer_low_absorb_ratio": {
        "base_by_phase": {
            "climax": 0.5,
            "divergence": 0.7,
            "ice_chaos": 0.6,
            "startup": 0.35,
        },
        "default": 0.4,
        "if_broken_rate_above": {"threshold": 0.5, "adjust_to": 0.7},
    },
    "max_recommendations": {
        "if_winrate_below": {
            "stage_keywords": ("高潮", "climax"),
            "threshold": 0.45,
            "lookback_lessons": 5,
            "adjust_delta": -2,
            "floor": 3,
        },
    },
    "score_penalty": {
        "relay": {
            "type_keys": ("relay",),
            "type_labels": ("接力票", "接力"),
            "if_winrate_below": 0.4,
            "lookback_lessons": 5,
            "penalty_points": 8.0,
        },
        "climax_relay": {
            "type_keys": ("relay",),
            "stage_keywords": ("高潮", "climax"),
            "if_winrate_below": 0.45,
            "penalty_points": 10.0,
        },
    },
}


@dataclass
class StrategyAdjustmentState:
    """一次复盘前的动态策略快照。"""

    bar_date: str
    phase: str
    phase_label: str
    participation_mode: str
    broken_rate: Optional[float]

    max_recommendations: int
    max_relay_in_pool: int
    prefer_low_absorb_ratio: float
    max_total_position_pct: int
    max_single_position_pct: int

    score_penalties: Dict[str, float] = field(default_factory=dict)
    adjustments: List[Dict[str, Any]] = field(default_factory=list)
    referenced_lessons: List[str] = field(default_factory=list)
    lesson_rules_applied: List[str] = field(default_factory=list)
    params_before: Dict[str, Any] = field(default_factory=dict)
    degraded: bool = False
    degrade_reason: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def params_after(self) -> Dict[str, Any]:
        return {
            "max_recommendations": self.max_recommendations,
            "max_relay_in_pool": self.max_relay_in_pool,
            "prefer_low_absorb_ratio": self.prefer_low_absorb_ratio,
            "max_total_position_pct": self.max_total_position_pct,
            "max_single_position_pct": self.max_single_position_pct,
            "score_penalties": dict(self.score_penalties),
        }

    def explain_brief(self) -> str:
        lines = [
            f"阶段 {self.phase_label}({self.phase}) · 模式 {self.participation_mode}",
            f"推荐上限 {self.max_recommendations} 只 · 接力池上限 {self.max_relay_in_pool} 只",
            f"低吸占比目标 {self.prefer_low_absorb_ratio:.0%} · 总仓≤{self.max_total_position_pct}%",
        ]
        for adj in self.adjustments[:6]:
            lines.append(f"- {adj.get('rule_id')}: {adj.get('reason')}")
        return "\n".join(lines)


def _params_snapshot(state: StrategyAdjustmentState) -> Dict[str, Any]:
    return {
        "max_recommendations": state.max_recommendations,
        "max_relay_in_pool": state.max_relay_in_pool,
        "prefer_low_absorb_ratio": round(state.prefer_low_absorb_ratio, 3),
        "max_total_position_pct": state.max_total_position_pct,
        "max_single_position_pct": state.max_single_position_pct,
        "score_penalties": dict(state.score_penalties),
    }


def _load_adjustment_history_file() -> List[Dict[str, Any]]:
    if not ADJUSTMENT_HISTORY_PATH.is_file():
        return []
    try:
        data = json.loads(ADJUSTMENT_HISTORY_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    if isinstance(data, dict):
        items = data.get("records") or data.get("history") or []
        return list(items) if isinstance(items, list) else []
    if isinstance(data, list):
        return data
    return []


def _save_adjustment_history_file(records: List[Dict[str, Any]]) -> None:
    ADJUSTMENT_HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": 1,
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "records": records[-200:],
    }
    ADJUSTMENT_HISTORY_PATH.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def append_adjustment_history(record: Dict[str, Any]) -> None:
    """写入 knowledge/adjustment_history.json（独立于 strategy_knowledge）。"""
    records = _load_adjustment_history_file()
    records.append(dict(record))
    _save_adjustment_history_file(records)
    logger.info(
        "[StrategyAdjuster] adjustment_history +1 bar_date=%s",
        record.get("bar_date"),
    )


def list_adjustment_history(*, limit: int = 10) -> List[Dict[str, Any]]:
    return _load_adjustment_history_file()[-limit:]


def _lesson_lookup(
    km: KnowledgeManager, lesson_ids: Sequence[str]
) -> List[Dict[str, Any]]:
    if not lesson_ids:
        return []
    want = {str(i) for i in lesson_ids if i}
    out: List[Dict[str, Any]] = []
    for item in km.list_lessons(limit=200):
        lid = str(item.get("id") or "")
        if lid in want:
            out.append(
                {
                    "id": lid,
                    "lesson_date": item.get("date"),
                    "eval_date": item.get("eval_date"),
                    "stage": item.get("stage"),
                    "type": item.get("type"),
                    "win_rate": item.get("win_rate"),
                    "lesson": (item.get("lesson") or "")[:160],
                    "rule": (item.get("rule") or "")[:160],
                }
            )
    return out


def _enrich_adjustments_with_lessons(
    adjustments: List[Dict[str, Any]],
    km: KnowledgeManager,
) -> List[Dict[str, Any]]:
    lessons_by_id = {
        str(x.get("id") or ""): x for x in km.list_lessons(limit=200)
    }
    enriched: List[Dict[str, Any]] = []
    for adj in adjustments:
        row = dict(adj)
        lid = str(row.get("lesson_id") or "")
        if not lid and row.get("rule_id") == "lesson_rule_text":
            pass
        meta = lessons_by_id.get(lid) if lid else None
        if meta:
            row.setdefault("lesson_date", meta.get("date"))
            row.setdefault("lesson_snippet", (meta.get("lesson") or "")[:100])
            row.setdefault("lesson_rule", (meta.get("rule") or "")[:120])
        enriched.append(row)
    return enriched


def generate_explanation(
    state: StrategyAdjustmentState,
    *,
    selected_candidate_rows: Optional[List[Dict[str, Any]]] = None,
    recommendation_target_n: Optional[int] = None,
    km: Optional[KnowledgeManager] = None,
) -> Dict[str, Any]:
    """
    结构化调整说明：rule_id、lesson、调整前/后参数、票池逻辑。
    """
    km = km or KnowledgeManager()
    before = dict(state.params_before) if state.params_before else {}
    after = state.params_after()
    adjustments = _enrich_adjustments_with_lessons(state.adjustments, km)
    lesson_details = _lesson_lookup(km, state.referenced_lessons)

    penalized = [
        r
        for r in (selected_candidate_rows or [])
        if (r.get("strategy_penalty") or {}).get("points")
    ]
    selected = selected_candidate_rows or []
    pool_lines = [
        "1. 程序评分排序后，按 `strategy_adjuster` 对弱势类型扣分（见上表 score_penalties）。",
        "2. 候选池按总分重排，再经 `_pick_diverse_candidate_rows` 保证票型分散。",
        f"3. 接力票入选不超过 **{state.max_relay_in_pool}** 只；推荐表目标 **{recommendation_target_n or state.max_recommendations}** 行。",
        f"4. 低吸打法目标占比约 **{state.prefer_low_absorb_ratio:.0%}**（LLM 须优先匹配）。",
    ]
    if penalized:
        codes = ", ".join(
            f"{r.get('code')}(-{(r.get('strategy_penalty') or {}).get('points')}分)"
            for r in penalized[:6]
        )
        pool_lines.append(f"5. 本批候选中被扣分：{codes}。")
    if state.degraded:
        pool_lines.insert(0, f"（降级）{state.degrade_reason or '使用静态 trading_framework'}")

    explanation: Dict[str, Any] = {
        "bar_date": state.bar_date,
        "as_of": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "emotion_phase": state.phase_label,
        "emotion_phase_key": state.phase,
        "participation_mode": state.participation_mode,
        "broken_rate": state.broken_rate,
        "params_before": before,
        "params_after": after,
        "adjustment_items": adjustments,
        "referenced_lessons": lesson_details,
        "referenced_lesson_ids": list(state.referenced_lessons),
        "lesson_rules_applied": list(state.lesson_rules_applied),
        "pool_logic_steps": pool_lines,
        "selected_pool_preview": [
            {
                "code": r.get("code"),
                "name": r.get("name"),
                "type": (r.get("candidate_type") or {}).get("label")
                or r.get("candidate_type_label"),
                "total": r.get("total"),
                "total_base": r.get("total_base"),
                "penalty": (r.get("strategy_penalty") or {}).get("points"),
            }
            for r in selected[:12]
        ],
        "degraded": state.degraded,
        "degrade_reason": state.degrade_reason,
    }
    explanation["markdown"] = format_adjustment_report_section(explanation)
    explanation["summary_compact"] = build_active_strategy_summary(
        active_strategy={
            "phase_label": state.phase_label,
            "params": after,
            "explanation": explanation,
            "adjustments": adjustments,
        },
        max_chars=600,
    )
    return explanation


def static_fallback_section(
    *,
    phase_label: str,
    phase: str,
    participation_mode: str,
    reason: str = "",
) -> str:
    """调整逻辑失败时的报告段落（不阻断复盘）。"""
    return "\n".join(
        [
            "## 策略调整说明",
            "",
            f"- **情绪阶段**：{phase_label}（`{phase}`）· 模式 `{participation_mode}`",
            f"- **状态**：动态调整未生效，使用 `trading_framework` 静态规则。",
            f"- **原因**：{reason or '未启用或执行异常'}",
            "",
        ]
    )


def format_adjustment_report_section(explanation: Dict[str, Any]) -> str:
    """复盘报告章节：## 策略调整说明"""
    lines = [
        "## 策略调整说明",
        "",
        "### 当前情绪阶段",
        "",
        f"- **阶段**：{explanation.get('emotion_phase') or '—'} "
        f"（`{explanation.get('emotion_phase_key') or '—'}`）",
        f"- **参与模式**：`{explanation.get('participation_mode') or '—'}`",
    ]
    br = explanation.get("broken_rate")
    if br is not None:
        try:
            lines.append(f"- **炸板率**：{float(br):.1%}")
        except (TypeError, ValueError):
            pass
    if explanation.get("degraded"):
        lines.append(
            f"- **说明**：动态调整已降级 — {explanation.get('degrade_reason') or '静态规则'}"
        )

    lines.extend(["", "### 参考的知识库教训", ""])
    refs = explanation.get("referenced_lessons") or []
    if refs:
        for les in refs[:8]:
            wr = les.get("win_rate")
            wr_s = f"{float(wr) * 100:.0f}%" if wr is not None else "—"
            lines.append(
                f"- `{les.get('id')}` · 信号日 **{les.get('lesson_date')}** · "
                f"{les.get('stage')}/{les.get('type')} · 胜率 {wr_s}"
            )
            if les.get("lesson"):
                lines.append(f"  - 教训：{les['lesson']}")
            if les.get("rule"):
                lines.append(f"  - 规则：{les['rule']}")
    else:
        lines.append("- （本次未匹配到知识库 lesson，仅使用内置 RULES）")

    rules = explanation.get("lesson_rules_applied") or []
    if rules:
        lines.append("")
        lines.append("**规则文本摘录**：")
        for r in rules[:5]:
            lines.append(f"- {r}")

    before = explanation.get("params_before") or {}
    after = explanation.get("params_after") or {}
    lines.extend(
        [
            "",
            "### 参数调整（前 → 后）",
            "",
            "| 参数 | 调整前 | 调整后 |",
            "| --- | ---: | ---: |",
            f"| 推荐上限 | {before.get('max_recommendations', '—')} | "
            f"{after.get('max_recommendations', '—')} |",
            f"| 接力池上限 | {before.get('max_relay_in_pool', '—')} | "
            f"{after.get('max_relay_in_pool', '—')} |",
            f"| 低吸占比目标 | {_fmt_ratio(before.get('prefer_low_absorb_ratio'))} | "
            f"{_fmt_ratio(after.get('prefer_low_absorb_ratio'))} |",
            f"| 总仓上限% | {before.get('max_total_position_pct', '—')} | "
            f"{after.get('max_total_position_pct', '—')} |",
            f"| 单票上限% | {before.get('max_single_position_pct', '—')} | "
            f"{after.get('max_single_position_pct', '—')} |",
            f"| 类型扣分 | {before.get('score_penalties') or {}} | "
            f"{after.get('score_penalties') or {}} |",
            "",
            "### 调整依据（rule_id）",
            "",
        ]
    )
    items = explanation.get("adjustment_items") or []
    if items:
        for adj in items:
            rid = adj.get("rule_id") or "—"
            reason = adj.get("reason") or ""
            extra = ""
            if adj.get("lesson_date"):
                extra += f" · lesson_date={adj.get('lesson_date')}"
            if adj.get("lesson_id"):
                extra += f" · lesson_id={adj.get('lesson_id')}"
            lines.append(f"- **[{rid}]**{extra} {reason}")
    else:
        lines.append("- 无额外动态规则触发，维持阶段默认参数。")

    lines.extend(["", "### 票池生成逻辑", ""])
    for step in explanation.get("pool_logic_steps") or []:
        lines.append(f"- {step}")

    preview = explanation.get("selected_pool_preview") or []
    if preview:
        lines.extend(["", "### 程序预选池摘要（送入 LLM 前）", ""])
        lines.append("| 代码 | 名称 | 类型 | 总分 | 扣分 |")
        lines.append("| --- | --- | --- | ---: | ---: |")
        for row in preview:
            lines.append(
                f"| {row.get('code')} | {row.get('name')} | {row.get('type')} | "
                f"{row.get('total')} | {row.get('penalty') or '—'} |"
            )

    lines.append("")
    return "\n".join(lines)


def _fmt_ratio(v: Any) -> str:
    if v is None:
        return "—"
    try:
        return f"{float(v):.0%}"
    except (TypeError, ValueError):
        return str(v)


def build_active_strategy_summary(
    *,
    active_strategy: Optional[Dict[str, Any]] = None,
    max_chars: int = 600,
) -> str:
    """Web 助手每轮注入（≤600 字）。"""
    km = KnowledgeManager()
    active = active_strategy or km.get_active_strategy()
    if not active:
        return "【动态策略】暂无 active_strategy，请先运行 --short-term-review。"

    expl = active.get("explanation") or {}
    params = active.get("params") or expl.get("params_after") or {}
    lines = [
        "【动态策略参数】",
        f"阶段 {active.get('phase_label') or expl.get('emotion_phase')} · "
        f"推荐≤{params.get('max_recommendations')}只 · "
        f"接力≤{params.get('max_relay_in_pool')}只 · "
        f"低吸占比{_fmt_ratio(params.get('prefer_low_absorb_ratio'))} · "
        f"总仓≤{params.get('max_total_position_pct')}%",
    ]
    items = expl.get("adjustment_items") or active.get("adjustments") or []
    if items:
        lines.append("【最新调整依据】")
        for adj in items[-4:]:
            rid = adj.get("rule_id") or "?"
            reason = str(adj.get("reason") or "")[:80]
            ld = adj.get("lesson_date") or ""
            lines.append(f"- [{rid}]{f'({ld})' if ld else ''} {reason}")
    refs = expl.get("referenced_lessons") or []
    if refs:
        les = refs[0]
        wr = les.get("win_rate")
        wr_s = f"{float(wr)*100:.0f}%" if wr is not None else "—"
        lines.append(
            f"【教训引用】{les.get('lesson_date')} {les.get('stage')}/"
            f"{les.get('type')} 胜率{wr_s}"
        )
    hist = list_adjustment_history(limit=1)
    if hist:
        lines.append(f"【最近调整记录】{hist[-1].get('as_of') or hist[-1].get('bar_date')}")

    text = "\n".join(lines)
    if len(text) <= max_chars:
        return text
    return text[: max_chars - 1] + "…"


def format_adjustment_history_display(*, limit: int = 10) -> str:
    records = list_adjustment_history(limit=limit)
    lines = [f"# 策略调整历史（最近 {limit} 条）", ""]
    if not records:
        lines.append("（暂无记录，请先运行 --short-term-review）")
        return "\n".join(lines)
    for rec in reversed(records):
        lines.append(f"## {rec.get('bar_date') or '—'} · {rec.get('as_of') or ''}")
        lines.append(
            f"- 阶段：{rec.get('phase_label')} · 模式 `{rec.get('participation_mode')}`"
        )
        before = rec.get("params_before") or {}
        after = rec.get("params_after") or {}
        lines.append(
            f"- 推荐上限 {before.get('max_recommendations')}→{after.get('max_recommendations')} · "
            f"接力 {before.get('max_relay_in_pool')}→{after.get('max_relay_in_pool')}"
        )
        for adj in (rec.get("adjustment_items") or [])[:4]:
            lines.append(f"  - [{adj.get('rule_id')}] {adj.get('reason')}")
        lines.append("")
    return "\n".join(lines)


def _stage_matches(lesson_stage: str, phase: str, phase_label: str) -> bool:
    blob = f"{lesson_stage}{phase_label}{phase}".lower()
    keys = {
        "climax": ("高潮", "climax"),
        "divergence": ("退潮", "divergence"),
        "ice_chaos": ("冰点", "ice", "chaos"),
        "startup": ("发酵", "主升", "startup"),
    }
    for token in keys.get(phase, (phase,)):
        if token and token.lower() in blob:
            return True
    return False


def _type_matches(lesson_type: str, keywords: Sequence[str]) -> bool:
    t = (lesson_type or "").lower()
    return any(k.lower() in t for k in keywords)


def _avg_winrate(
    lessons: List[Dict[str, Any]],
    *,
    phase: str,
    phase_label: str,
    type_keywords: Optional[Sequence[str]] = None,
    limit: int = 5,
) -> Tuple[Optional[float], List[str]]:
    matched: List[Tuple[float, str]] = []
    for item in reversed(lessons):
        wr = item.get("win_rate")
        if wr is None:
            continue
        if not _stage_matches(str(item.get("stage") or ""), phase, phase_label):
            continue
        if type_keywords and not _type_matches(str(item.get("type") or ""), type_keywords):
            continue
        matched.append((float(wr), str(item.get("id") or "")))
        if len(matched) >= limit:
            break
    if not matched:
        return None, []
    avg = sum(w for w, _ in matched) / len(matched)
    return avg, [i for _, i in matched if i]


def _st_winrate_from_history(
    *,
    lookback_rows: int = 8,
) -> Optional[float]:
    if not _WINRATE_HISTORY.is_file():
        return None
    try:
        rows = json.loads(_WINRATE_HISTORY.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(rows, list):
        return None
    rates: List[float] = []
    for row in reversed(rows[-lookback_rows:]):
        st = row.get("short_term_reco") or {}
        wr = st.get("close_win_rate")
        if wr is not None and not st.get("pending"):
            rates.append(float(wr))
    if not rates:
        return None
    return sum(rates) / len(rates)


def _apply_lesson_rules(
    state: StrategyAdjustmentState,
    lessons: List[Dict[str, Any]],
) -> None:
    """解析 lesson.rule 文本中的降仓/减接力提示。"""
    for item in reversed(lessons[-15:]):
        rule = str(item.get("rule") or "").strip()
        if not rule:
            continue
        lid = str(item.get("id") or "")
        if not _stage_matches(str(item.get("stage") or ""), state.phase, state.phase_label):
            continue
        lowered = False
        if "降至" in rule and "只" in rule:
            import re

            m = re.search(r"降至\s*(\d+)\s*只", rule)
            if m:
                cap = int(m.group(1))
                if cap < state.max_recommendations:
                    state.max_recommendations = cap
                    lowered = True
        if "接力" in rule and ("<" in rule or "低于" in rule or "减少" in rule):
            if state.max_relay_in_pool > 0:
                state.max_relay_in_pool = max(0, state.max_relay_in_pool - 1)
                lowered = True
        if "低吸" in rule and ("优先" in rule or "提高" in rule):
            if state.prefer_low_absorb_ratio < 0.75:
                state.prefer_low_absorb_ratio = min(
                    0.85, state.prefer_low_absorb_ratio + 0.15
                )
                lowered = True
        if lowered:
            state.lesson_rules_applied.append(rule[:120])
            if lid and lid not in state.referenced_lessons:
                state.referenced_lessons.append(lid)
            state.adjustments.append(
                {
                    "rule_id": "lesson_rule_text",
                    "reason": rule[:160],
                    "lesson_id": lid,
                }
            )


def compute_strategy_adjustments(
    *,
    phase: str,
    phase_label: str,
    participation_mode: str,
    broken_rate: Optional[float] = None,
    bar_date: Optional[str] = None,
    base_max_recommendations: Optional[int] = None,
    base_max_total_position_pct: int = 20,
    base_max_single_position_pct: int = 10,
    km: Optional[KnowledgeManager] = None,
) -> StrategyAdjustmentState:
    """根据当前情绪 + 知识库 + 胜率历史计算动态参数。"""
    km = km or KnowledgeManager()
    lessons = km.list_lessons(limit=30)

    base_reco = base_max_recommendations
    if base_reco is None:
        base_reco = max_recommendations_for_mode(participation_mode)

    relay_rule = RULES["max_relay_in_pool"]
    max_relay = int(
        (relay_rule.get("base_by_mode") or {}).get(participation_mode, 3)
    )

    ratio_rule = RULES["prefer_low_absorb_ratio"]
    low_ratio = float(
        (ratio_rule.get("base_by_phase") or {}).get(phase)
        or ratio_rule.get("default", 0.4)
    )

    max_total = base_max_total_position_pct
    max_single = base_max_single_position_pct
    if participation_mode == "empty_or_minimal":
        max_total = min(max_total, 5)
        max_single = min(max_single, 3)
    elif participation_mode == "light_only":
        max_total = min(max_total, 20)
        max_single = min(max_single, 10)

    state = StrategyAdjustmentState(
        bar_date=bar_date or datetime.now().strftime("%Y-%m-%d"),
        phase=phase,
        phase_label=phase_label,
        participation_mode=participation_mode,
        broken_rate=broken_rate,
        max_recommendations=base_reco,
        max_relay_in_pool=max_relay,
        prefer_low_absorb_ratio=low_ratio,
        max_total_position_pct=max_total,
        max_single_position_pct=max_single,
    )
    state.params_before = _params_snapshot(state)

    # 炸板率高 → 提高低吸占比
    br_rule = ratio_rule.get("if_broken_rate_above") or {}
    if broken_rate is not None and float(broken_rate) > float(
        br_rule.get("threshold", 0.5)
    ):
        target = float(br_rule.get("adjust_to", 0.7))
        if target > state.prefer_low_absorb_ratio:
            state.prefer_low_absorb_ratio = target
            state.adjustments.append(
                {
                    "rule_id": "if_broken_rate_above",
                    "reason": f"炸板率 {broken_rate:.1%} > 50%，低吸占比调至 {target:.0%}",
                }
            )

    # 接力类型近期胜率
    wr_cfg = relay_rule.get("if_winrate_below") or {}
    avg_relay, ids = _avg_winrate(
        lessons,
        phase=phase,
        phase_label=phase_label,
        type_keywords=wr_cfg.get("type_keywords"),
        limit=int(wr_cfg.get("lookback_lessons", 5)),
    )
    if avg_relay is not None and avg_relay < float(wr_cfg.get("threshold", 0.45)):
        delta = int(wr_cfg.get("adjust_delta", -2))
        floor = int(wr_cfg.get("floor", 0))
        new_cap = max(floor, state.max_relay_in_pool + delta)
        if new_cap != state.max_relay_in_pool:
            state.adjustments.append(
                {
                    "rule_id": "max_relay_if_winrate_below",
                    "reason": (
                        f"近{wr_cfg.get('lookback_lessons')}条同类教训接力胜率 "
                        f"{avg_relay:.1%} < 45%，接力池 {state.max_relay_in_pool}→{new_cap}"
                    ),
                    "avg_winrate": avg_relay,
                }
            )
            state.max_relay_in_pool = new_cap
            state.referenced_lessons.extend(ids)

    # 高潮期总推荐数
    reco_cfg = RULES["max_recommendations"].get("if_winrate_below") or {}
    if phase == "climax" or "高潮" in phase_label:
        avg_st, ids2 = _avg_winrate(
            lessons,
            phase=phase,
            phase_label=phase_label,
            type_keywords=reco_cfg.get("stage_keywords"),
            limit=int(reco_cfg.get("lookback_lessons", 5)),
        )
        hist_wr = _st_winrate_from_history()
        use_wr = avg_st if avg_st is not None else hist_wr
        if use_wr is not None and use_wr < float(reco_cfg.get("threshold", 0.45)):
            delta = int(reco_cfg.get("adjust_delta", -2))
            floor = int(reco_cfg.get("floor", 3))
            new_reco = max(floor, state.max_recommendations + delta)
            if new_reco < state.max_recommendations:
                state.adjustments.append(
                    {
                        "rule_id": "max_reco_climax_winrate",
                        "reason": (
                            f"高潮期近期 ST 胜率 {use_wr:.1%} < 45%，"
                            f"推荐上限 {state.max_recommendations}→{new_reco}"
                        ),
                        "avg_winrate": use_wr,
                    }
                )
                state.max_recommendations = new_reco
                state.referenced_lessons.extend(ids2)
                state.max_total_position_pct = min(state.max_total_position_pct, 15)

    # 打分扣减
    for pen_id, pen in (RULES.get("score_penalty") or {}).items():
        if not isinstance(pen, dict):
            continue
        stage_kw = pen.get("stage_keywords")
        if stage_kw and not any(
            k.lower() in f"{phase_label}{phase}".lower() for k in stage_kw
        ):
            continue
        avg_wr, ids3 = _avg_winrate(
            lessons,
            phase=phase,
            phase_label=phase_label,
            type_keywords=pen.get("type_labels") or ("接力",),
            limit=int(pen.get("lookback_lessons", 5)),
        )
        threshold = float(pen.get("if_winrate_below", 0.4))
        if avg_wr is not None and avg_wr < threshold:
            pts = float(pen.get("penalty_points", 8))
            state.score_penalties[pen_id] = pts
            state.adjustments.append(
                {
                    "rule_id": f"score_penalty_{pen_id}",
                    "reason": f"类型胜率 {avg_wr:.1%} < {threshold:.0%}，扣分 {pts}",
                    "avg_winrate": avg_wr,
                }
            )
            state.referenced_lessons.extend(ids3)

    _apply_lesson_rules(state, lessons)

    # 退潮/冰点禁接力
    if participation_mode == "empty_or_minimal":
        state.max_relay_in_pool = 0

    return state


def _candidate_type_key(row: Dict[str, Any]) -> str:
    ct = row.get("candidate_type") or {}
    if isinstance(ct, dict) and ct.get("key"):
        return str(ct["key"])
    label = str(row.get("candidate_type_label") or "")
    if "接力" in label:
        return "relay"
    if "低吸" in label:
        return "dip_buy"
    if "趋势" in label:
        return "trend"
    return "other"


def adjust_candidate_rows(
    rows: List[Dict[str, Any]],
    state: StrategyAdjustmentState,
) -> List[Dict[str, Any]]:
    """对候选行应用总分扣减（保留原始分）。"""
    out: List[Dict[str, Any]] = []
    for row in rows:
        r = dict(row)
        key = _candidate_type_key(r)
        penalty = 0.0
        reasons: List[str] = []
        for pen_id, pts in state.score_penalties.items():
            pen = RULES.get("score_penalty", {}).get(pen_id) or {}
            keys = tuple(pen.get("type_keys") or ())
            labels = tuple(pen.get("type_labels") or ())
            label = str((r.get("candidate_type") or {}).get("label") or "")
            if key in keys or any(lb in label for lb in labels):
                penalty += float(pts)
                reasons.append(pen_id)
        base = float(r.get("total") or 0.0)
        if penalty > 0:
            r["total_base"] = base
            r["total"] = max(0.0, base - penalty)
            r["strategy_penalty"] = {
                "points": penalty,
                "reasons": reasons,
            }
        out.append(r)
    return out


def enforce_relay_cap_on_selection(
    rows: List[Dict[str, Any]],
    state: StrategyAdjustmentState,
) -> List[Dict[str, Any]]:
    """限制入选池中的接力票数量。"""
    cap = state.max_relay_in_pool
    if cap < 0:
        return rows
    relay_rows = [
        r for r in rows if _candidate_type_key(r) == "relay"
    ]
    non_relay = [r for r in rows if _candidate_type_key(r) != "relay"]
    if len(relay_rows) <= cap:
        return rows
    relay_sorted = sorted(
        relay_rows,
        key=lambda r: float(r.get("total") or 0),
        reverse=True,
    )
    kept = relay_sorted[:cap]
    dropped = relay_sorted[cap:]
    for d in dropped:
        logger.info(
            "[StrategyAdjuster] 接力池超限剔除 %s %s (cap=%s)",
            d.get("code"),
            d.get("name"),
            cap,
        )
    merged = kept + non_relay
    # 保持原顺序近似：按原 rows 顺序过滤
    kept_codes = {str(r.get("code")) for r in merged}
    return [r for r in rows if str(r.get("code")) in kept_codes]


def adjust_recommendations(
    base_recommendations: List[Dict[str, Any]],
    current_stage: str,
    *,
    phase_label: str = "",
    participation_mode: str = "full",
    broken_rate: Optional[float] = None,
    bar_date: Optional[str] = None,
    state: Optional[StrategyAdjustmentState] = None,
    persist: bool = True,
) -> Tuple[List[Dict[str, Any]], StrategyAdjustmentState]:
    """
    调整明日推荐候选（扣分 + 接力上限）。

    current_stage: emotion.phase（如 climax / divergence）
    """
    if state is None:
        state = compute_strategy_adjustments(
            phase=current_stage,
            phase_label=phase_label,
            participation_mode=participation_mode,
            broken_rate=broken_rate,
            bar_date=bar_date,
        )
    adjusted = adjust_candidate_rows(base_recommendations, state)
    adjusted = enforce_relay_cap_on_selection(adjusted, state)
    if persist:
        persist_strategy_state(state)
    return adjusted, state


def persist_strategy_state(
    state: StrategyAdjustmentState,
    *,
    km: Optional[KnowledgeManager] = None,
    explanation: Optional[Dict[str, Any]] = None,
    selected_candidate_rows: Optional[List[Dict[str, Any]]] = None,
    recommendation_target_n: Optional[int] = None,
) -> Dict[str, Any]:
    km = km or KnowledgeManager()
    if explanation is None:
        explanation = generate_explanation(
            state,
            selected_candidate_rows=selected_candidate_rows,
            recommendation_target_n=recommendation_target_n,
            km=km,
        )
    params_after = state.params_after()
    payload = {
        "as_of": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "bar_date": state.bar_date,
        "phase": state.phase,
        "phase_label": state.phase_label,
        "participation_mode": state.participation_mode,
        "params": params_after,
        "params_before": state.params_before or explanation.get("params_before"),
        "params_after": params_after,
        "adjustments": explanation.get("adjustment_items") or state.adjustments,
        "referenced_lessons": state.referenced_lessons,
        "lesson_rules_applied": state.lesson_rules_applied,
        "explain": state.explain_brief(),
        "explanation": explanation,
        "summary_compact": explanation.get("summary_compact") or "",
    }
    if not payload["summary_compact"]:
        payload["summary_compact"] = build_active_strategy_summary(
            active_strategy=payload, max_chars=600
        )
    km.set_active_strategy(payload)
    history_record = {
        "as_of": payload["as_of"],
        "bar_date": state.bar_date,
        "phase": state.phase,
        "phase_label": state.phase_label,
        "participation_mode": state.participation_mode,
        "params_before": payload["params_before"],
        "params_after": params_after,
        "adjustment_items": payload["adjustments"],
        "referenced_lesson_ids": state.referenced_lessons,
        "referenced_lessons": explanation.get("referenced_lessons"),
        "degraded": state.degraded,
        "degrade_reason": state.degrade_reason,
    }
    append_adjustment_history(history_record)
    logger.info(
        "[StrategyAdjuster] 已写入 active_strategy + adjustment_history bar_date=%s",
        state.bar_date,
    )
    return explanation


def format_strategy_display(
    *,
    km: Optional[KnowledgeManager] = None,
    recompute: bool = False,
    bar_date: Optional[str] = None,
) -> str:
    """CLI / 助手：`--show-strategy` 文本。"""
    km = km or KnowledgeManager()
    active = km.get_active_strategy()
    lines = ["# 当前动态策略参数（Phase 3.1）", ""]

    if active and not recompute:
        lines.append(f"更新时间：{active.get('as_of') or '—'}")
        lines.append(f"基准日：{active.get('bar_date') or '—'}")
        lines.append(
            f"阶段：{active.get('phase_label') or '—'} ({active.get('phase') or '—'})"
        )
        compact = active.get("summary_compact") or build_active_strategy_summary(
            active_strategy=active, max_chars=800
        )
        lines.append("")
        lines.append("## 摘要")
        lines.append(compact)
        params = active.get("params") or {}
        before = active.get("params_before") or {}
        lines.append("")
        lines.append("## 参数（当前）")
        lines.append(f"- 推荐上限：{params.get('max_recommendations')} 只")
        lines.append(f"- 接力池上限：{params.get('max_relay_in_pool')} 只")
        lines.append(
            f"- 低吸占比目标：{float(params.get('prefer_low_absorb_ratio', 0)):.0%}"
        )
        lines.append(f"- 总仓上限：{params.get('max_total_position_pct')}%")
        lines.append(f"- 单票上限：{params.get('max_single_position_pct')}%")
        penalties = params.get("score_penalties") or {}
        if penalties:
            lines.append(f"- 类型扣分：{penalties}")
        if before:
            lines.append("")
            lines.append("## 参数（调整前）")
            lines.append(f"- 推荐上限：{before.get('max_recommendations')}")
            lines.append(f"- 接力池：{before.get('max_relay_in_pool')}")
        lines.append("")
        lines.append("## 最新调整依据")
        expl = active.get("explanation") or {}
        for adj in expl.get("adjustment_items") or active.get("adjustments") or []:
            ld = adj.get("lesson_date") or ""
            lid = adj.get("lesson_id") or ""
            suffix = ""
            if ld or lid:
                suffix = f" ({ld or lid})"
            lines.append(f"- [{adj.get('rule_id')}]{suffix} {adj.get('reason')}")
        refs = expl.get("referenced_lessons") or []
        if not refs and active.get("referenced_lessons"):
            lines.append("")
            lines.append(f"参考教训 ID：{', '.join(active.get('referenced_lessons')[:8])}")
        elif refs:
            lines.append("")
            lines.append("## 引用教训")
            for les in refs[:5]:
                lines.append(
                    f"- {les.get('lesson_date')} [{les.get('id')}] "
                    f"{les.get('lesson', '')[:60]}"
                )
        rules = active.get("lesson_rules_applied") or []
        if rules:
            lines.append("")
            lines.append("## 知识库规则摘录")
            for r in rules[:5]:
                lines.append(f"- {r}")
        return "\n".join(lines)

    lines.append("（无已落盘 active_strategy，请先运行 --short-term-review）")
    return "\n".join(lines)


def load_or_compute_for_bar(
    bar_date: str,
    *,
    phase: str,
    phase_label: str,
    participation_mode: str,
    broken_rate: Optional[float] = None,
) -> StrategyAdjustmentState:
    km = KnowledgeManager()
    active = km.get_active_strategy()
    if (
        active
        and str(active.get("bar_date") or "") == bar_date
        and str(active.get("phase") or "") == phase
    ):
        p = active.get("params") or {}
        return StrategyAdjustmentState(
            bar_date=bar_date,
            phase=phase,
            phase_label=phase_label,
            participation_mode=participation_mode,
            broken_rate=broken_rate,
            max_recommendations=int(p.get("max_recommendations") or 10),
            max_relay_in_pool=int(p.get("max_relay_in_pool") or 3),
            prefer_low_absorb_ratio=float(p.get("prefer_low_absorb_ratio") or 0.4),
            max_total_position_pct=int(p.get("max_total_position_pct") or 20),
            max_single_position_pct=int(p.get("max_single_position_pct") or 10),
            score_penalties=dict(p.get("score_penalties") or {}),
            adjustments=list(active.get("adjustments") or []),
            referenced_lessons=list(active.get("referenced_lessons") or []),
            lesson_rules_applied=list(active.get("lesson_rules_applied") or []),
        )
    return compute_strategy_adjustments(
        phase=phase,
        phase_label=phase_label,
        participation_mode=participation_mode,
        broken_rate=broken_rate,
        bar_date=bar_date,
    )
