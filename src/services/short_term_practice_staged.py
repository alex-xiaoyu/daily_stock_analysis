# -*- coding: utf-8 -*-
"""次日推荐分步流水线：本地 digest + plan JSON + 模板组装方向段 + 小 Prompt 填买点。"""

from __future__ import annotations

import json
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from src.agent.llm_adapter import LLMToolAdapter
from src.agent.runner import RunLoopResult
from src.config import Config

logger = logging.getLogger(__name__)

_REPO = Path(__file__).resolve().parents[2]
_PLAN_CACHE_DIR = _REPO / "data" / "short_term_assistant"

_RE_JSON_FENCE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.I)
_RE_CODE = re.compile(r"^\d{6}$")


@dataclass
class PracticeStagedResult:
    success: bool
    content: str = ""
    error: Optional[str] = None
    total_steps: int = 0
    models_used: List[str] = field(default_factory=list)
    total_tokens: int = 0
    stage_log: List[str] = field(default_factory=list)

    def to_run_loop_result(self) -> RunLoopResult:
        ok = self.success and bool((self.content or "").strip())
        return RunLoopResult(
            success=ok,
            content=self.content or "",
            tool_calls_log=[],
            total_steps=self.total_steps,
            total_tokens=self.total_tokens,
            provider=self.models_used[-1] if self.models_used else "",
            models_used=list(self.models_used),
            finish_reason="stop" if ok else "error",
            messages=[],
            error=self.error if not ok else None,
        )


def _extract_json_object(text: str) -> Optional[Dict[str, Any]]:
    raw = (text or "").strip()
    if not raw:
        return None
    m = _RE_JSON_FENCE.search(raw)
    if m:
        raw = m.group(1).strip()
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        start, end = raw.find("{"), raw.rfind("}")
        if start >= 0 and end > start:
            try:
                data = json.loads(raw[start : end + 1])
                return data if isinstance(data, dict) else None
            except json.JSONDecodeError:
                return None
    return None


def _leader_code_set(picker: Dict[str, Any]) -> Set[str]:
    codes: Set[str] = set()
    for key in ("limit_pool_leaders", "board_ladder"):
        for row in picker.get(key) or []:
            if isinstance(row, dict) and row.get("code"):
                codes.add(str(row["code"]).strip().zfill(6)[-6:])
    name_map = picker.get("name_map")
    if isinstance(name_map, dict):
        codes.update(str(c).zfill(6)[-6:] for c in name_map if str(c).isdigit())
    return codes


def _parse_direction_codes(direction: Dict[str, Any]) -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []
    codes_raw = direction.get("codes")
    if not isinstance(codes_raw, list):
        return out
    for c in codes_raw[:2]:
        if isinstance(c, dict):
            code = str(c.get("code") or "").strip().zfill(6)[-6:]
            name = str(c.get("name") or "").strip()
        else:
            code = str(c).strip().zfill(6)[-6:]
            name = ""
        if _RE_CODE.fullmatch(code):
            out.append((code, name))
    return out


def _normalize_plan_codes(
    plan: Dict[str, Any],
    *,
    name_map: Dict[str, str],
    leader_codes: Set[str],
) -> Dict[str, Any]:
    """用程序 name_map 校正 plan 内代码与名称。"""
    directions = plan.get("directions")
    if not isinstance(directions, list):
        return plan
    strict_pool = len(leader_codes) >= 6
    for d in directions:
        if not isinstance(d, dict):
            continue
        fixed: List[Dict[str, str]] = []
        for code, _stated in _parse_direction_codes(d):
            if strict_pool and code not in leader_codes:
                continue
            canonical = name_map.get(code) or _stated
            fixed.append({"code": code, "name": canonical})
        if len(fixed) >= 2:
            d["codes"] = fixed[:2]
    return plan


def _validate_direction_plan(
    plan: Dict[str, Any],
    *,
    leader_codes: Set[str],
) -> List[str]:
    errors: List[str] = []
    directions = plan.get("directions")
    if not isinstance(directions, list) or len(directions) < 3:
        errors.append("directions 不足 3 个")
        return errors

    all_codes: List[str] = []
    styles: List[str] = []
    strict_pool = len(leader_codes) >= 6
    for i, d in enumerate(directions[:3], start=1):
        if not isinstance(d, dict):
            errors.append(f"方向{i} 非对象")
            continue
        parsed = _parse_direction_codes(d)
        if len(parsed) < 2:
            errors.append(f"方向{i} codes 不足 2 条")
            continue
        for code, _ in parsed:
            all_codes.append(code)
            if strict_pool and code not in leader_codes:
                errors.append(f"方向{i} 代码 {code} 不在涨停池")
        style = str(d.get("style") or d.get("title") or "").strip()
        if style:
            styles.append(style)
        theme = str(d.get("theme") or "").strip()
        title = str(d.get("title") or "").strip()
        if theme and title and theme not in title and title not in theme:
            if not re.search(re.escape(theme[:2]), title, re.I):
                errors.append(f"方向{i} theme/title 不一致：{theme!r} vs {title!r}")

    dup = sorted({c for c in all_codes if all_codes.count(c) > 1})
    if dup:
        errors.append(f"跨方向重复代码：{', '.join(dup)}")
    if len(all_codes) < 6:
        errors.append(f"总代码数不足 6：当前 {len(all_codes)}")

    if len(set(styles)) < 2 and len(styles) >= 3:
        errors.append("方向间打法种类不足 2 种")
    return errors


def _plan_cache_path(bar_date: str) -> Path:
    return _PLAN_CACHE_DIR / f"plan_{bar_date}.json"


def _load_cached_plan(bar_date: str) -> Optional[Dict[str, Any]]:
    p = _plan_cache_path(bar_date)
    if not p.is_file():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) and data.get("directions") else None
    except (OSError, json.JSONDecodeError):
        return None


def _save_plan_cache(bar_date: str, plan: Dict[str, Any]) -> None:
    try:
        _PLAN_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        _plan_cache_path(bar_date).write_text(
            json.dumps(plan, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except OSError as exc:
        logger.debug("[PracticeStaged] plan cache write failed: %s", exc)


def _build_plan_system_prompt() -> str:
    return (
        "你是 A 股短线助手。任务：仅根据输入拟定次日推荐框架，输出 JSON，不写八节大盘。\n"
        "规则：≥3 方向；每方向 exactly 2 只股票（6 位代码+名称）；6 码全局不重复；"
        "≥2 种打法（接力/趋势/低吸/潜伏）；核心逻辑须引用 digest 与休市消息面（若有）。\n"
        "代码必须全部来自候选池 JSON 的 limit_pool_leaders / board_ladder；"
        "名称必须与候选池一致；theme 须与 title 一致。\n"
        "禁止编造不在候选池的代码；禁止输出 Markdown 正文。"
    )


def _build_plan_user_prompt(
    *,
    bar_date: str,
    digest: str,
    picker: Dict[str, Any],
    strategy_summary: str,
    news_block: str,
) -> str:
    picker_json = json.dumps(picker, ensure_ascii=False, indent=2)
    parts = [
        f"行情基准日 {bar_date}（行情数据截止该日收盘；消息面可更新至更晚）",
        "",
        f"【策略约束】\n{strategy_summary or '退潮偏防守'}",
        "",
        f"【极致复盘摘要 · 只读】\n{digest}",
    ]
    if news_block:
        parts.extend(["", news_block])
    parts.extend(
        [
            "",
            f"【候选池 JSON】\n```json\n{picker_json}\n```",
            "",
            "输出 JSON（不要其它文字）：",
            "{",
            '  "directions": [',
            "    {",
            '      "id": 1,',
            '      "style": "低吸",',
            '      "title": "【低吸】电力",',
            '      "theme": "电力",',
            '      "logic": "因…所以…（引用 digest）",',
            '      "codes": [{"code":"600726","name":"华电能源"},{"code":"000539","name":"粤电力Ａ"}]',
            "    }",
            "  ],",
            '  "discipline_lines": ["总仓≤5%", "单票≤3%"],',
            '  "basis_note": "依据 assistant_market 归档第二节资金轮动"',
            "}",
        ]
    )
    return "\n".join(parts)


def _build_buy_points_system_prompt() -> str:
    return (
        "你是 A 股短线助手。仅输出 JSON，为给定方向的 2 只股票填写可执行买点四要素。\n"
        "字段：time_window（如 09:35-10:00）、price_rule（如 ≤6.20元）、"
        "volume_ratio（如 ≥1.3）、pattern（分时形态描述）。\n"
        "禁止 Markdown；禁止改代码或名称。"
    )


def _build_buy_points_user_prompt(
    *,
    direction: Dict[str, Any],
    digest: str,
    news_block: str,
) -> str:
    d_json = json.dumps(direction, ensure_ascii=False, indent=2)
    parts = [
        f"【复盘摘要】\n{digest[:2500]}",
    ]
    if news_block:
        parts.extend(["", news_block[:2000]])
    parts.extend(
        [
            "",
            f"【本方向计划 · JSON】\n```json\n{d_json}\n```",
            "",
            "输出 JSON：",
            '{ "ticket1": {"time_window":"09:35-10:00","price_rule":"≤X元",'
            '"volume_ratio":"≥1.3","pattern":"回踩MA5企稳"},'
            ' "ticket2": {...},'
            ' "position":"总仓4.5%单票2.2%",'
            ' "stop_loss":"跌破买入价-1.5%",'
            ' "take_profit":"+8%~+10%" }',
        ]
    )
    return "\n".join(parts)


def _default_buy_detail() -> Dict[str, str]:
    return {
        "time_window": "09:35-10:00",
        "price_rule": "≤昨收×1.02",
        "volume_ratio": "≥1.2",
        "pattern": "分时回踩均线企稳",
    }


def _parse_buy_points(raw: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    base = _default_buy_detail()
    if not raw:
        return {"ticket1": dict(base), "ticket2": dict(base)}
    out: Dict[str, Any] = {}
    for key in ("ticket1", "ticket2"):
        t = raw.get(key) if isinstance(raw.get(key), dict) else {}
        out[key] = {
            "time_window": str(t.get("time_window") or base["time_window"]).strip(),
            "price_rule": str(t.get("price_rule") or base["price_rule"]).strip(),
            "volume_ratio": str(t.get("volume_ratio") or base["volume_ratio"]).strip(),
            "pattern": str(t.get("pattern") or base["pattern"]).strip(),
        }
    out["position"] = str(raw.get("position") or "总仓 4.5%，单票 2.2%").strip()
    out["stop_loss"] = str(raw.get("stop_loss") or "跌破买入价 **-1.5%**").strip()
    out["take_profit"] = str(raw.get("take_profit") or "+8% ~ +10%").strip()
    return out


def render_direction_markdown(
    idx: int,
    direction: Dict[str, Any],
    buys: Dict[str, Any],
    *,
    name_map: Optional[Dict[str, str]] = None,
) -> str:
    """按固定模板渲染单方向 Markdown（代码/名称来自 plan + name_map）。"""
    title = str(direction.get("title") or direction.get("theme") or f"方向{idx}").strip()
    logic = str(direction.get("logic") or "").strip()
    codes = _parse_direction_codes(direction)
    if len(codes) < 2:
        return ""
    nm = name_map or {}
    lines = [f"### 方向{idx}：{title}", ""]
    if logic:
        lines.append(f"- **核心逻辑**：{logic}")
    for t_idx, (code, stated) in enumerate(codes[:2], start=1):
        name = nm.get(code) or stated or code
        bkey = f"ticket{t_idx}"
        b = buys.get(bkey) if isinstance(buys.get(bkey), dict) else _default_buy_detail()
        lines.append(f"- **推荐票{t_idx}**：{code} **{name}**")
        lines.append(
            f"  - **买点条件**：{b.get('time_window', '09:35-10:00')}，"
            f"价格 **{b.get('price_rule', '≤昨收')}**，"
            f"量比 **{b.get('volume_ratio', '≥1.2')}**，"
            f"{b.get('pattern', '分时均线企稳')}"
        )
    lines.extend(
        [
            "",
            f"**仓位**：{buys.get('position', '总仓 4.5%，单票 2.2%')}",
            "**止损 / 止盈**：",
            f"- 止损：{buys.get('stop_loss', '跌破买入价 -1.5%')}",
            f"- 止盈：{buys.get('take_profit', '+8% ~ +10%')}",
            "",
            "---",
        ]
    )
    return "\n".join(lines).strip()


def _call_text_step(
    llm_adapter: LLMToolAdapter,
    cfg: Config,
    *,
    system: str,
    user: str,
    timeout: Optional[float],
    max_tokens: int,
) -> Tuple[str, str, int]:
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]
    resp = llm_adapter.call_text(
        messages,
        max_tokens=max_tokens,
        timeout=timeout,
        temperature=float(getattr(cfg, "short_term_llm_temperature", 0.4)),
    )
    content = (resp.content or "").strip()
    model = getattr(resp, "model", "") or resp.provider or ""
    tokens = int((resp.usage or {}).get("total_tokens", 0) or 0)
    if (resp.provider or "") == "error" or content.startswith("All LLM models failed"):
        raise RuntimeError(content or "llm_empty")
    return content, model, tokens


def _is_rate_limit_error(exc: BaseException) -> bool:
    s = str(exc).lower()
    return "429" in s or "rate-limit" in s or "rate limit" in s


def _assemble_reco_section(
    direction_blocks: List[str],
    plan: Dict[str, Any],
    *,
    bar_date: str = "",
    news_overlay: Optional[Dict[str, Any]] = None,
) -> str:
    as_of = ""
    if isinstance(news_overlay, dict):
        as_of = str(news_overlay.get("as_of") or "").strip()
    header_note = ""
    if bar_date and as_of:
        n = int(news_overlay.get("count") or 0) if isinstance(news_overlay, dict) else 0
        header_note = (
            f"> 行情基准日 **{bar_date}**；休市/周末消息面截至 **{as_of}**"
            f"（同花顺快讯 {n} 条，逻辑可引用、勿编造）。"
        )
    lines = ["三、次日实战推荐", ""]
    if header_note:
        lines.extend([header_note, ""])
    lines.extend(b for b in direction_blocks if b)
    discipline = plan.get("discipline_lines") or []
    if isinstance(discipline, list) and discipline:
        lines.extend(["", "## 操作纪律摘要", ""])
        for item in discipline[:8]:
            lines.append(f"- {str(item).strip()}")
    basis = str(plan.get("basis_note") or "").strip()
    lines.extend(["", "## 依据说明", ""])
    if basis:
        lines.append(basis)
    else:
        lines.append(
            "大盘八节来自本地 assistant_market 归档；"
            "推荐段由分步 LLM 根据 digest、涨停池与休市消息面生成。"
        )
    return "\n".join(lines).strip()


def run_practice_staged_recommendations(
    *,
    bar_date: str,
    snapshot: Dict[str, Any],
    market_archive: Dict[str, Any],
    llm_adapter: LLMToolAdapter,
    cfg: Config,
    progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> PracticeStagedResult:
    """分步次日推荐：plan JSON → 填买点 → 模板组装 → merge 归档八节。"""
    from src.services.short_term_assistant_practice import (
        build_post_bar_news_overlay,
        build_practice_picker_context,
        format_post_bar_news_for_prompt,
        get_assistant_market_body_for_practice,
        get_assistant_market_digest_for_practice,
        merge_practice_with_market_archive,
    )

    t0 = time.time()
    total_timeout = float(
        getattr(cfg, "short_term_practice_staged_timeout_s", 900) or 900
    )
    step_timeout = float(
        getattr(cfg, "short_term_practice_staged_step_timeout_s", 180) or 180
    )
    parallel = bool(getattr(cfg, "short_term_practice_staged_parallel", False))
    max_tokens_plan = min(
        int(getattr(cfg, "short_term_agent_max_tokens", 8192) or 8192), 4096
    )
    max_tokens_buy = min(
        int(getattr(cfg, "short_term_agent_max_tokens", 8192) or 8192), 2048
    )

    def _deadline_remaining() -> Optional[float]:
        if total_timeout <= 0:
            return None
        return max(0.0, total_timeout - (time.time() - t0))

    def _progress(event: Dict[str, Any]) -> None:
        if progress_callback:
            progress_callback(event)

    digest = get_assistant_market_digest_for_practice(bar_date, max_chars=4500) or ""
    if not digest:
        archive_body = get_assistant_market_body_for_practice(bar_date, max_chars=2000)
        digest = archive_body or ""
    picker = build_practice_picker_context(snapshot, market_archive)
    leader_codes = _leader_code_set(picker)
    name_map = dict(picker.get("name_map") or {})

    news_overlay = build_post_bar_news_overlay(
        bar_date,
        limit=25,
        refresh=bool(getattr(cfg, "short_term_practice_news_refresh", True)),
    )
    news_block = format_post_bar_news_for_prompt(news_overlay)

    strategy_summary = str(snapshot.get("active_strategy_summary") or "").strip()
    if snapshot.get("strategy_knowledge_summary"):
        strategy_summary = (
            strategy_summary
            + "\n"
            + str(snapshot.get("strategy_knowledge_summary") or "")[:400]
        ).strip()

    result = PracticeStagedResult(success=False)
    steps = 0
    models_used: List[str] = []
    total_tokens = 0
    rate_limit_hits = 0

    _progress({"type": "generating", "message": "阶段 1/3：拟定方向与 6 码（小 Prompt）…"})

    plan: Optional[Dict[str, Any]] = _load_cached_plan(bar_date)
    plan_errors: List[str] = []
    if plan:
        plan = _normalize_plan_codes(plan, name_map=name_map, leader_codes=leader_codes)
        plan_errors = _validate_direction_plan(plan, leader_codes=leader_codes)
        if plan_errors:
            plan = None

    if not plan:
        for attempt in range(3):
            rem = _deadline_remaining()
            if rem is not None and rem <= 5:
                result.error = "分步推荐总超时（阶段1）"
                return result
            if rate_limit_hits >= 2:
                result.error = "阶段1失败：模型限流(429)，请稍后重试"
                result.total_steps = steps
                result.models_used = models_used
                result.total_tokens = total_tokens
                return result
            per_step = step_timeout if rem is None else min(step_timeout, rem)
            try:
                raw, model, tok = _call_text_step(
                    llm_adapter,
                    cfg,
                    system=_build_plan_system_prompt(),
                    user=_build_plan_user_prompt(
                        bar_date=bar_date,
                        digest=digest,
                        picker=picker,
                        strategy_summary=strategy_summary[:600],
                        news_block=news_block,
                    ),
                    timeout=per_step,
                    max_tokens=max_tokens_plan,
                )
                steps += 1
                total_tokens += tok
                if model:
                    models_used.append(model)
                parsed = _extract_json_object(raw)
                if not parsed:
                    plan_errors = ["阶段1 JSON 解析失败"]
                    continue
                parsed = _normalize_plan_codes(
                    parsed, name_map=name_map, leader_codes=leader_codes
                )
                plan_errors = _validate_direction_plan(parsed, leader_codes=leader_codes)
                if plan_errors:
                    logger.warning(
                        "[PracticeStaged] plan validation attempt=%s: %s",
                        attempt + 1,
                        "; ".join(plan_errors[:3]),
                    )
                    continue
                plan = parsed
                _save_plan_cache(bar_date, plan)
                break
            except Exception as exc:
                logger.warning("[PracticeStaged] plan step failed: %s", exc)
                plan_errors = [str(exc)[:200]]
                if _is_rate_limit_error(exc):
                    rate_limit_hits += 1
                    time.sleep(min(2.0, _deadline_remaining() or 2.0))

    if not plan:
        result.error = "阶段1失败：" + ("; ".join(plan_errors[:3]) or "无法拟定方向")
        result.total_steps = steps
        result.models_used = models_used
        result.total_tokens = total_tokens
        return result

    directions = list(plan.get("directions") or [])[:3]

    def _fill_buys(idx: int, direction: Dict[str, Any]) -> Tuple[int, str, str, int]:
        rem = _deadline_remaining()
        if rem is not None and rem <= 5:
            raise TimeoutError(f"方向{idx} 总超时")
        per_step = step_timeout if rem is None else min(step_timeout, rem)
        buys = _parse_buy_points(None)
        try:
            raw, model, tok = _call_text_step(
                llm_adapter,
                cfg,
                system=_build_buy_points_system_prompt(),
                user=_build_buy_points_user_prompt(
                    direction=direction,
                    digest=digest,
                    news_block=news_block,
                ),
                timeout=per_step,
                max_tokens=max_tokens_buy,
            )
            parsed = _extract_json_object(raw)
            if parsed:
                buys = _parse_buy_points(parsed)
            block = render_direction_markdown(
                idx, direction, buys, name_map=name_map
            )
            return idx, block, model, tok
        except Exception as exc:
            if _is_rate_limit_error(exc):
                raise
            logger.warning("[PracticeStaged] buy points fallback dir=%s: %s", idx, exc)
            block = render_direction_markdown(
                idx, direction, buys, name_map=name_map
            )
            return idx, block, "", 0

    _progress(
        {
            "type": "generating",
            "message": (
                "阶段 2/3：并行填写买点…"
                if parallel
                else "阶段 2/3：串行填写买点…"
            ),
        }
    )

    direction_blocks: Dict[int, str] = {}
    dir_errors: List[str] = []

    if parallel:
        with ThreadPoolExecutor(max_workers=3) as pool:
            futures = {
                pool.submit(_fill_buys, i, d): i
                for i, d in enumerate(directions, start=1)
            }
            for fut in as_completed(futures):
                idx = futures[fut]
                _progress({"type": "generating", "message": f"方向 {idx}/3 生成中…"})
                try:
                    i, block, model, tok = fut.result()
                    if block:
                        direction_blocks[i] = block
                    steps += 1
                    total_tokens += tok
                    if model:
                        models_used.append(model)
                except Exception as exc:
                    dir_errors.append(f"方向{idx}: {exc}")
                    if _is_rate_limit_error(exc):
                        rate_limit_hits += 1
    else:
        for i, d in enumerate(directions, start=1):
            _progress({"type": "generating", "message": f"方向 {i}/3 生成中…"})
            if rate_limit_hits >= 2:
                dir_errors.append(f"方向{i}: 模型限流(429)")
                continue
            try:
                idx, block, model, tok = _fill_buys(i, d)
                if block:
                    direction_blocks[idx] = block
                steps += 1
                total_tokens += tok
                if model:
                    models_used.append(model)
            except Exception as exc:
                dir_errors.append(f"方向{i}: {exc}")
                if _is_rate_limit_error(exc):
                    rate_limit_hits += 1

    for i, d in enumerate(directions, start=1):
        if direction_blocks.get(i):
            continue
        if rate_limit_hits >= 2:
            break
        rem = _deadline_remaining()
        if rem is not None and rem <= 5:
            break
        _progress({"type": "generating", "message": f"重试方向 {i}/3…"})
        try:
            idx, block, model, tok = _fill_buys(i, d)
            if block:
                direction_blocks[idx] = block
            steps += 1
            total_tokens += tok
            if model:
                models_used.append(model)
        except Exception as exc:
            dir_errors.append(f"方向{i} 重试: {exc}")

    ordered_blocks = [
        direction_blocks[i] for i in sorted(direction_blocks) if direction_blocks.get(i)
    ]
    if len(ordered_blocks) < 3:
        result.error = "阶段2失败：" + ("; ".join(dir_errors[:4]) or "方向段落不足 3")
        result.total_steps = steps
        result.models_used = models_used
        result.total_tokens = total_tokens
        return result

    _progress({"type": "generating", "message": "阶段 3/3：组装推荐段并合并归档…"})
    reco = _assemble_reco_section(
        ordered_blocks,
        plan,
        bar_date=bar_date,
        news_overlay=news_overlay,
    )
    archive_body = get_assistant_market_body_for_practice(bar_date, max_chars=0) or ""
    merged = merge_practice_with_market_archive(archive_body, reco)

    result.success = True
    result.content = merged
    result.total_steps = steps
    result.models_used = models_used
    result.total_tokens = total_tokens
    result.stage_log = [
        f"plan_ok directions={len(directions)}",
        f"blocks={len(ordered_blocks)}",
        f"parallel={parallel}",
        f"news_count={news_overlay.get('count', 0)}",
    ]
    logger.info(
        "[PracticeStaged] ok bar=%s steps=%s tokens=%s parallel=%s news=%s",
        bar_date,
        steps,
        total_tokens,
        parallel,
        news_overlay.get("count"),
    )
    return result
