# -*- coding: utf-8 -*-
"""从券商持仓截图提取成本、现价与盈亏。"""

from __future__ import annotations

import json
import logging
from typing import Any, List, Optional, Tuple

from data_provider.base import normalize_stock_code
from src.services.holdings_snapshot import HoldingPosition, HoldingsSnapshot, build_snapshot_from_positions
from src.services.image_stock_extractor import (
    ALLOWED_MIME,
    MAX_SIZE_BYTES,
    _FAKE_CODES,
    _normalize_code,
    _verify_image_magic_bytes,
    extract_from_image_with_prompt,
)

logger = logging.getLogger(__name__)

HOLDINGS_EXTRACT_PROMPT = """请分析这张 A 股券商持仓/交易截图，提取每一行可见持仓。

输出：仅返回 JSON 数组，不要 markdown、不要解释。
每个元素为对象，字段如下（能从图中读到的必填，读不到可省略）：
- code: 6 位 A 股代码（必填）
- name: 股票简称（必填）
- cost_price: 成本价/成本（数字）
- current_price: 现价/当前价（数字）
- daily_pnl_pct: 当日盈亏百分比（数字，亏损为负，如 -5.3 表示 -5.3%）
- daily_pnl_amount: 当日盈亏金额（数字，亏损为负）
- quantity: 持仓股数（整数，优先「持仓」列；若只有「可用」且持仓不可见可省略）
- market_value: 市值（数字）
- confidence: high|medium|low

注意：
- 成本/现价可能是「成本/现价」合并列，用斜杠分隔的两个数字。
- 忽略「隐藏 N 只」等汇总行；只提取能看清的股票行。
- 禁止编造图中没有的数字。

示例：
[{"code":"300442","name":"润泽科技","cost_price":108.725,"current_price":91.58,"daily_pnl_pct":-5.303,"quantity":200,"market_value":18316,"confidence":"high"}]

未找到持仓返回：[]"""


def _parse_holdings_from_text(text: str) -> List[HoldingPosition]:
    cleaned = text.strip()
    for start in ("```json", "```"):
        if cleaned.startswith(start):
            cleaned = cleaned[len(start) :].strip()
            break
    end_idx = cleaned.rfind("```")
    if end_idx >= 0:
        cleaned = cleaned[:end_idx].strip()

    parsed: Any = None
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        try:
            from json_repair import repair_json

            parsed = repair_json(cleaned, return_objects=True)
        except Exception:
            parsed = None

    if not isinstance(parsed, list):
        return []

    result: List[HoldingPosition] = []
    seen: set[str] = set()
    for item in parsed:
        if not isinstance(item, dict):
            continue
        code_raw = item.get("code")
        if not isinstance(code_raw, str):
            continue
        code = _normalize_code(code_raw)
        if not code or code in seen or code in _FAKE_CODES:
            continue
        seen.add(code)
        name = item.get("name")
        name_s = name.strip() if isinstance(name, str) and name.strip() else None

        def _num(key: str) -> Optional[float]:
            val = item.get(key)
            if val is None:
                return None
            try:
                if isinstance(val, str):
                    val = val.replace(",", "").replace("%", "").strip()
                return float(val)
            except (TypeError, ValueError):
                return None

        qty = item.get("quantity")
        quantity = None
        if qty is not None:
            try:
                quantity = int(float(str(qty).replace(",", "")))
            except (TypeError, ValueError):
                quantity = None

        conf = str(item.get("confidence") or "medium").lower()
        if conf not in {"high", "medium", "low"}:
            conf = "medium"

        result.append(
            HoldingPosition(
                code=code,
                name=name_s,
                cost_price=_num("cost_price"),
                current_price=_num("current_price"),
                daily_pnl_pct=_num("daily_pnl_pct"),
                daily_pnl_amount=_num("daily_pnl_amount"),
                quantity=quantity,
                market_value=_num("market_value"),
                confidence=conf,
            )
        )
    return result


def extract_holdings_from_image(
    image_bytes: bytes,
    mime_type: str,
) -> Tuple[HoldingsSnapshot, str]:
    """
    从持仓截图提取成本/盈亏并构建快照。

    Returns:
        (snapshot, raw_llm_text)
    """
    mime_type = (mime_type or "image/jpeg").strip().lower().split(";")[0].strip()
    if mime_type not in ALLOWED_MIME:
        raise ValueError(f"不支持的图片类型: {mime_type}")
    if not image_bytes:
        raise ValueError("图片内容为空")
    if len(image_bytes) > MAX_SIZE_BYTES:
        raise ValueError(f"图片超过 {MAX_SIZE_BYTES // (1024 * 1024)}MB 限制")
    _verify_image_magic_bytes(image_bytes, mime_type)

    raw = extract_from_image_with_prompt(
        image_bytes, mime_type, HOLDINGS_EXTRACT_PROMPT, max_tokens=2048
    )
    positions = _parse_holdings_from_text(raw)
    if not positions:
        raise ValueError("未能从图片识别到有效持仓，请确保截图为清晰的持仓列表")
    snapshot = build_snapshot_from_positions(positions, source="image")
    logger.info(
        "[HoldingsExtractor] 识别 %s 只: %s",
        len(positions),
        [f"{p.code}({p.name})" for p in positions[:6]],
    )
    return snapshot, raw
