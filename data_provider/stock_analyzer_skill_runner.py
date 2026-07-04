# -*- coding: utf-8 -*-
"""调用 vendored 上游 ``fetch_stock.py``（优先于内联复刻）。"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

_REPO_ROOT = Path(__file__).resolve().parents[1]
_DEFAULT_SCRIPT = (
    _REPO_ROOT / "scripts" / "vendor" / "stock_analyzer_skill" / "fetch_stock.py"
)


def use_upstream_script() -> bool:
    return os.getenv("EASTMONEY_SKILL_USE_UPSTREAM_SCRIPT", "true").lower() != "false"


def upstream_script_path() -> Path:
    custom = (os.getenv("EASTMONEY_SKILL_SCRIPT_PATH") or "").strip()
    if custom:
        return Path(custom).expanduser()
    return _DEFAULT_SCRIPT


def _normalize_upstream_snapshot(payload: Dict[str, Any]) -> Dict[str, Any]:
    """将上游 JSON 转为 eastmoney_skill_bridge 统一结构。"""
    if not payload.get("success"):
        return payload
    raw = payload.get("data") or {}
    data: Dict[str, Any] = dict(raw)
    for key in (
        "price",
        "change",
        "open",
        "prev_close",
        "high",
        "low",
        "pe",
        "pb",
        "limit_up",
        "limit_down",
    ):
        val = data.get(key)
        if isinstance(val, str) and val not in ("", "-"):
            try:
                data[f"{key}_num"] = float(val.replace(",", ""))
            except ValueError:
                pass
    cp = data.get("change_percent")
    if isinstance(cp, str) and cp.endswith("%"):
        try:
            data["change_pct"] = float(cp.rstrip("%"))
        except ValueError:
            pass
    tr = data.get("turnover")
    if isinstance(tr, str) and tr.endswith("%"):
        try:
            data["turnover_rate"] = float(tr.rstrip("%"))
        except ValueError:
            pass
    vr = data.get("volume_ratio")
    if isinstance(vr, str) and vr not in ("", "-"):
        try:
            data["volume_ratio"] = float(vr)
        except ValueError:
            pass
    if data.get("price_num") is not None:
        data["price"] = data["price_num"]
    if data.get("change_num") is not None:
        data["change_amount"] = data["change_num"]
    payload = dict(payload)
    payload["data"] = data
    payload["source"] = "stock_analyzer_skill_script"
    return payload


def _run_upstream_cmd(
    cmd: list,
    *,
    timeout_s: int = 120,
    cwd: Optional[Path] = None,
) -> Dict[str, Any]:
    script = upstream_script_path()
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=max(15, int(timeout_s)),
            cwd=str(cwd or script.parent),
        )
    except subprocess.TimeoutExpired:
        return {
            "success": False,
            "error": f"上游脚本超时 ({timeout_s}s)",
            "source": "stock_analyzer_skill_script",
        }
    except Exception as exc:
        return {
            "success": False,
            "error": str(exc),
            "source": "stock_analyzer_skill_script",
        }

    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()[:500]
        return {
            "success": False,
            "error": err or f"exit {proc.returncode}",
            "source": "stock_analyzer_skill_script",
        }

    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        return {
            "success": False,
            "error": f"上游输出非 JSON: {exc}",
            "source": "stock_analyzer_skill_script",
        }


def run_upstream_fetch(
    code: str,
    *,
    market: str = "auto",
    fund_flow: bool = False,
    full_page: bool = False,
    timeout_s: int = 120,
) -> Dict[str, Any]:
    """子进程执行上游 ``fetch_stock.py``（API / --fund-flow / --full-page）。"""
    script = upstream_script_path()
    if not script.is_file():
        return {
            "success": False,
            "error": f"上游脚本不存在: {script}",
            "source": "stock_analyzer_skill_script",
        }

    cmd = [
        sys.executable,
        str(script),
        str(code),
        "--market",
        market or "auto",
        "--output",
        "json",
    ]
    if fund_flow:
        cmd.append("--fund-flow")
    if full_page:
        cmd.append("--full-page")

    payload = _run_upstream_cmd(cmd, timeout_s=timeout_s)
    if fund_flow or full_page:
        return payload
    return _normalize_upstream_snapshot(payload)


def run_upstream_url(url: str, *, timeout_s: int = 120) -> Dict[str, Any]:
    """子进程 ``fetch_stock.py --url``：Playwright 打开任意东财页面并取正文。"""
    script = upstream_script_path()
    if not script.is_file():
        return {
            "success": False,
            "error": f"上游脚本不存在: {script}",
            "source": "stock_analyzer_skill_script",
        }
    cmd = [
        sys.executable,
        str(script),
        "--url",
        str(url),
        "--output",
        "json",
    ]
    return _run_upstream_cmd(cmd, timeout_s=timeout_s)
