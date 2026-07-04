# -*- coding: utf-8 -*-
"""分析/复盘运行诊断：记录慢步骤、失败与数据缺口，供后续优化。"""

from __future__ import annotations

import json
import logging
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

logger = logging.getLogger(__name__)

_REPO = Path(__file__).resolve().parents[2]
_DEFAULT_DIR = _REPO / "data" / "analysis_diagnostics"
_INDEX_FILE = _DEFAULT_DIR / "runs.jsonl"
_SLOW_STEP_MS = 8000


class AnalysisRunDiagnostics:
    """单次分析运行的轻量诊断收集器。"""

    def __init__(
        self,
        *,
        run_type: str,
        bar_date: str = "",
        session_id: str = "",
        slow_step_ms: int = _SLOW_STEP_MS,
    ) -> None:
        self.run_type = run_type
        self.bar_date = bar_date
        self.session_id = session_id
        self.slow_step_ms = max(1000, int(slow_step_ms))
        self.started_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self._t0 = time.monotonic()
        self.steps: List[Dict[str, Any]] = []
        self.issues: List[Dict[str, Any]] = []
        self.meta: Dict[str, Any] = {}

    def note(self, key: str, value: Any) -> None:
        self.meta[key] = value

    def issue(
        self,
        code: str,
        message: str,
        *,
        severity: str = "warning",
        **extra: Any,
    ) -> None:
        row: Dict[str, Any] = {
            "code": code,
            "message": message,
            "severity": severity,
        }
        if extra:
            row.update(extra)
        self.issues.append(row)
        log_fn = logger.warning if severity in ("warning", "error") else logger.info
        log_fn("[AnalysisDiag] %s %s: %s", self.run_type, code, message)

    @contextmanager
    def step(self, name: str) -> Iterator[None]:
        t0 = time.monotonic()
        err: Optional[str] = None
        try:
            yield
        except Exception as exc:
            err = str(exc)
            raise
        finally:
            elapsed_ms = int((time.monotonic() - t0) * 1000)
            row = {"name": name, "elapsed_ms": elapsed_ms, "ok": err is None}
            if err:
                row["error"] = err[:500]
            self.steps.append(row)
            if elapsed_ms >= self.slow_step_ms:
                self.issue(
                    "slow_step",
                    f"{name} 耗时 {elapsed_ms}ms",
                    severity="warning",
                    step=name,
                    elapsed_ms=elapsed_ms,
                )
            if err:
                self.issue(
                    "step_failed",
                    f"{name}: {err[:200]}",
                    severity="error",
                    step=name,
                )

    def record_market_facts_gaps(self, facts: Dict[str, Any]) -> None:
        """从 market_facts 提取常见数据缺口。"""
        if not facts:
            self.issue("market_facts_missing", "market_facts 为空", severity="error")
            return

        missing = list(facts.get("missing_fields") or [])
        for field in missing:
            self.issue(
                "data_gap",
                f"缺失字段: {field}",
                severity="warning",
                field=field,
            )

        snd = facts.get("sector_news_drivers") or {}
        snd_status = str(snd.get("status") or "")
        sectors = list(snd.get("sectors") or [])
        with_news = sum(1 for s in sectors if (s.get("driver_count") or 0) > 0)
        self.note(
            "sector_news_drivers",
            {
                "status": snd_status,
                "source": snd.get("source"),
                "ths_updated_at": snd.get("ths_updated_at") or snd.get("updated_at"),
                "sectors_total": len(sectors),
                "sectors_with_news": with_news,
            },
        )
        if snd_status not in ("ok",):
            self.issue(
                "sector_news_unavailable",
                f"板块新闻不可用（status={snd_status or '—'}）",
                severity="warning",
            )
        elif with_news == 0:
            self.issue(
                "sector_news_empty",
                "板块新闻 status=ok 但无有效标题",
                severity="warning",
            )
        elif with_news < max(1, len(sectors) // 2):
            self.issue(
                "sector_news_partial",
                f"仅 {with_news}/{len(sectors)} 个板块命中新闻",
                severity="info",
            )

        ext = self.meta.get("external_review") or {}
        if isinstance(ext, dict) and ext.get("status") not in ("ok", None, ""):
            self.issue(
                "external_review_skipped",
                f"外部观点检索未成功: {ext.get('status')} {ext.get('error', '')}"[:200],
                severity="info",
            )

    def absorb_agent_loop(self, result: Any, *, timeout_s: Optional[float] = None) -> None:
        """从小助手 agent loop 结果提取慢工具/失败。"""
        if result is None:
            return
        self.note("agent_total_steps", getattr(result, "total_steps", None))
        self.note("agent_finish_reason", getattr(result, "finish_reason", ""))
        if getattr(result, "error", None):
            self.issue(
                "agent_error",
                str(result.error)[:300],
                severity="error",
            )
        if timeout_s and getattr(result, "finish_reason", "") == "timeout":
            self.issue(
                "agent_timeout",
                f"对话超时（预算 {timeout_s}s）",
                severity="warning",
            )
        for entry in getattr(result, "tool_calls_log", None) or []:
            tool = str(entry.get("tool") or "")
            elapsed = entry.get("elapsed_ms")
            if entry.get("error"):
                self.issue(
                    "tool_failed",
                    f"{tool}: {str(entry.get('error'))[:160]}",
                    severity="warning",
                    tool=tool,
                )
            elif isinstance(elapsed, (int, float)) and elapsed >= self.slow_step_ms:
                self.issue(
                    "slow_tool",
                    f"{tool} 耗时 {int(elapsed)}ms",
                    severity="warning",
                    tool=tool,
                    elapsed_ms=int(elapsed),
                )

    def to_dict(self) -> Dict[str, Any]:
        elapsed_ms = int((time.monotonic() - self._t0) * 1000)
        errors = [i for i in self.issues if i.get("severity") == "error"]
        warnings = [i for i in self.issues if i.get("severity") == "warning"]
        return {
            "run_type": self.run_type,
            "bar_date": self.bar_date,
            "session_id": self.session_id,
            "started_at": self.started_at,
            "finished_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "elapsed_ms": elapsed_ms,
            "step_count": len(self.steps),
            "issue_count": len(self.issues),
            "error_count": len(errors),
            "warning_count": len(warnings),
            "steps": self.steps,
            "issues": self.issues,
            "meta": self.meta,
        }

    def save(self, *, base_dir: Optional[Path] = None) -> Path:
        payload = self.to_dict()
        out_dir = base_dir or _DEFAULT_DIR
        out_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        bd = (self.bar_date or "unknown").replace("-", "")
        fname = f"{self.run_type}_{bd}_{ts}.json"
        path = out_dir / fname
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        _append_index(path, payload)
        logger.info(
            "[AnalysisDiag] 已记录 %s issues=%s → %s",
            self.run_type,
            len(self.issues),
            path.name,
        )
        return path


def _append_index(path: Path, payload: Dict[str, Any]) -> None:
    _INDEX_FILE.parent.mkdir(parents=True, exist_ok=True)
    line = {
        "file": path.name,
        "run_type": payload.get("run_type"),
        "bar_date": payload.get("bar_date"),
        "session_id": payload.get("session_id"),
        "started_at": payload.get("started_at"),
        "elapsed_ms": payload.get("elapsed_ms"),
        "issue_count": payload.get("issue_count"),
        "error_count": payload.get("error_count"),
        "warning_count": payload.get("warning_count"),
    }
    with _INDEX_FILE.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(line, ensure_ascii=False) + "\n")


def ths_news_store_status() -> Dict[str, Any]:
    """同花顺本地快讯库状态（后台轮询持续更新）。"""
    try:
        from src.services.ths_realtime_news_store import DEFAULT_STORE_PATH, load_store

        store = load_store()
        items = list(store.get("items") or [])
        return {
            "path": str(DEFAULT_STORE_PATH),
            "updated_at": store.get("updated_at"),
            "item_count": len(items),
            "fetch_meta": store.get("fetch_meta"),
        }
    except Exception as exc:
        return {"status": "error", "error": str(exc)[:200]}
