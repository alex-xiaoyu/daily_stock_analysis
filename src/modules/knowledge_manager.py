# -*- coding: utf-8 -*-
"""策略知识库：读写 knowledge/strategy_knowledge.json。"""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

_REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_KNOWLEDGE_PATH = _REPO_ROOT / "knowledge" / "strategy_knowledge.json"


def _now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class KnowledgeManager:
    """strategy_knowledge.json 读写与摘要注入。"""

    def __init__(self, path: Optional[Path] = None) -> None:
        self.path = Path(path) if path else DEFAULT_KNOWLEDGE_PATH

    def load(self) -> Dict[str, Any]:
        if not self.path.is_file():
            return {"version": 1, "updated_at": None, "lessons": []}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {"version": 1, "updated_at": None, "lessons": []}
        if not isinstance(data, dict):
            return {"version": 1, "updated_at": None, "lessons": []}
        lessons = data.get("lessons")
        if not isinstance(lessons, list):
            data["lessons"] = []
        return data

    def save(self, data: Dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = dict(data)
        data["version"] = int(data.get("version") or 1)
        data["updated_at"] = _now_iso()
        self.path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def list_lessons(self, *, limit: int = 50) -> List[Dict[str, Any]]:
        lessons = self.load().get("lessons") or []
        if not isinstance(lessons, list):
            return []
        return list(lessons[-limit:])

    def find_lesson(
        self,
        *,
        signal_date: str,
        eval_date: Optional[str] = None,
        report_file: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        for item in reversed(self.list_lessons(limit=500)):
            if str(item.get("date") or "") != signal_date:
                continue
            if eval_date and str(item.get("eval_date") or "") != eval_date:
                continue
            if report_file and str(item.get("report_file") or "") != report_file:
                continue
            return item
        return None

    def add_lesson(
        self,
        date: str,
        stage: str,
        type: str,
        win_rate: Optional[float],
        lesson: str,
        suggestion: str,
        *,
        rule: str = "",
        eval_date: Optional[str] = None,
        report_file: Optional[str] = None,
        discipline_win_rate: Optional[float] = None,
        sources: Optional[Dict[str, Any]] = None,
        lesson_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        追加一条教训记录。

        date: 信号日（报告技术面基准日）
        """
        data = self.load()
        lessons: List[Dict[str, Any]] = list(data.get("lessons") or [])
        entry: Dict[str, Any] = {
            "id": lesson_id or f"{date}:{eval_date or 'na'}:{uuid.uuid4().hex[:8]}",
            "date": date,
            "eval_date": eval_date,
            "stage": (stage or "").strip(),
            "type": (type or "").strip(),
            "win_rate": win_rate,
            "discipline_win_rate": discipline_win_rate,
            "lesson": (lesson or "").strip(),
            "suggestion": (suggestion or "").strip(),
            "rule": (rule or "").strip(),
            "report_file": report_file,
            "sources": sources or {},
            "created_at": _now_iso(),
        }
        lessons.append(entry)
        data["lessons"] = lessons
        self.save(data)
        return entry

    def get_master_playbook(self) -> Optional[Dict[str, Any]]:
        """永久参考：主流游资选票心法（master_selection_playbook）。"""
        data = self.load()
        pb = data.get("master_selection_playbook")
        return pb if isinstance(pb, dict) else None

    def build_playbook_summary(self, *, max_chars: int = 600) -> str:
        """供助手注入的游资心法浓缩摘要。"""
        pb = self.get_master_playbook()
        if not pb:
            return ""
        mandate = str(pb.get("mandate_short") or "").strip()
        philosophy = str(pb.get("core_philosophy") or "").strip()
        selection = pb.get("selection_system") if isinstance(pb.get("selection_system"), dict) else {}
        stages = pb.get("stage_based_strategy") if isinstance(pb.get("stage_based_strategy"), dict) else {}
        lines = ["【游资选票心法 · 永久参考】"]
        if mandate:
            lines.append(mandate)
        if philosophy:
            lines.append(f"核心哲学：{philosophy}")
        filt = selection.get("一级过滤") or []
        if filt:
            lines.append(f"一级过滤：{'；'.join(str(x) for x in filt)}")
        ban = selection.get("禁做") or []
        if ban:
            lines.append(f"禁做：{'；'.join(str(x) for x in ban)}")
        if stages:
            stage_bits = [f"{k}→{v}" for k, v in stages.items()]
            lines.append("阶段策略：" + " | ".join(stage_bits))
        text = "\n".join(lines)
        if len(text) <= max_chars:
            return text
        return text[: max_chars - 1] + "…"

    def build_summary(self, *, max_chars: int = 800) -> str:
        """供短线助手注入的最新教训摘要（含永久游资心法）。"""
        parts: List[str] = []
        playbook = self.build_playbook_summary(max_chars=min(500, max_chars))
        if playbook:
            parts.append(playbook)

        lessons = self.list_lessons(limit=12)
        if not lessons:
            if parts:
                parts.append("（暂无复盘教训；收盘后可运行 --short-term-review 或 --generate-lessons）")
                text = "\n\n".join(parts)
                return text if len(text) <= max_chars else text[: max_chars - 1] + "…"
            return "（暂无 strategy_knowledge 记录；可收盘后运行 --short-term-review 或 --generate-lessons）"

        lines: List[str] = ["【策略知识库 · 最近教训】"]
        for item in reversed(lessons[-8:]):
            d = item.get("date") or "?"
            ev = item.get("eval_date") or "?"
            stage = item.get("stage") or "—"
            typ = item.get("type") or "—"
            wr = item.get("win_rate")
            wr_s = f"{float(wr) * 100:.0f}%" if wr is not None else "—"
            lesson = str(item.get("lesson") or "").strip()
            rule = str(item.get("rule") or "").strip()
            if len(lesson) > 120:
                lesson = lesson[:120] + "…"
            lines.append(f"- {d}→eval{ev} | {stage}/{typ} | 收盘胜率{wr_s} | {lesson}")
            if rule:
                r = rule if len(rule) <= 100 else rule[:100] + "…"
                lines.append(f"  规则: {r}")

        parts.append("\n".join(lines))
        text = "\n\n".join(parts)
        if len(text) <= max_chars:
            return text
        return text[: max_chars - 1] + "…"

    def get_active_strategy(self) -> Optional[Dict[str, Any]]:
        data = self.load()
        active = data.get("active_strategy")
        return active if isinstance(active, dict) else None

    def set_active_strategy(self, payload: Dict[str, Any]) -> None:
        """写入当前动态策略参数（Phase 3.1）。"""
        data = self.load()
        data["active_strategy"] = dict(payload)
        hist = list(data.get("adjustment_history") or [])
        hist.append(dict(payload))
        data["adjustment_history"] = hist[-80:]
        self.save(data)

    def list_adjustment_history(self, *, limit: int = 20) -> List[Dict[str, Any]]:
        data = self.load()
        hist = data.get("adjustment_history") or []
        if not isinstance(hist, list):
            return []
        return list(hist[-limit:])
