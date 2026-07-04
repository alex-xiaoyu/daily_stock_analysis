# -*- coding: utf-8 -*-
"""短线 Web 对话 Agent API（独立于问股 Agent）。"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from api.v1.endpoints.agent import TOOL_DISPLAY_NAMES
from src.config import get_config
from src.core.core_analysis_prompt import is_practice_recommendation_query
from src.services.short_term_chat_agent import (
    SESSION_PREFIX,
    normalize_session_id,
    run_short_term_chat,
)
from src.services.short_term_chat_context import (
    build_short_term_chat_memory_snapshot,
    build_welcome_snapshot_markdown,
)

logger = logging.getLogger(__name__)

router = APIRouter()


class ShortTermChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=8000)
    session_id: Optional[str] = None


class ShortTermChatResponse(BaseModel):
    success: bool
    content: str
    session_id: str
    error: Optional[str] = None
    archived_report: Optional[str] = Field(
        None,
        description="已归档的实战报告路径（reports/assistant_practice_*.md），供胜率回测",
    )
    validation: Optional[Dict[str, Any]] = Field(
        None,
        description="产出后验结果（errors/warnings/方向数/推荐票数等）",
    )
    archived_market_report: Optional[str] = Field(
        None,
        description="已归档的大盘分析 Markdown（reports/assistant_market_*.md）",
    )


class MemorySnapshotResponse(BaseModel):
    snapshot: Dict[str, Any]
    welcome_markdown: str = ""


class SessionsResponse(BaseModel):
    sessions: List[Dict[str, Any]]


class SessionMessagesResponse(BaseModel):
    session_id: str
    messages: List[Dict[str, Any]]


def _ensure_llm_ready() -> None:
    config = get_config()
    if not config.is_agent_available():
        raise HTTPException(
            status_code=400,
            detail="未配置可用 LLM（请在设置中配置 Agent/LLM 通道，含免费 OpenRouter 模型）",
        )


@router.get("/memory", response_model=MemorySnapshotResponse)
async def get_memory_snapshot(refresh: bool = True):
    """返回当前本地记忆快照 + Web 首条欢迎 Markdown。

    ``refresh=true``（默认）：打开助手时拉 live 指数/资金流并刷新 market_facts。
    """
    snap = await asyncio.to_thread(
        build_short_term_chat_memory_snapshot,
        cache_only=not refresh,
        force_refresh=refresh,
    )
    welcome = await asyncio.to_thread(build_welcome_snapshot_markdown, snap)
    return MemorySnapshotResponse(snapshot=snap, welcome_markdown=welcome)


@router.post("/chat", response_model=ShortTermChatResponse)
async def short_term_chat(request: ShortTermChatRequest):
    _ensure_llm_ready()
    sid = normalize_session_id(request.session_id)
    result = await asyncio.to_thread(
        run_short_term_chat,
        request.message,
        session_id=sid,
        config=get_config(),
    )
    return ShortTermChatResponse(
        success=result.success,
        content=result.content,
        session_id=result.session_id,
        error=result.error,
        archived_report=result.archived_report,
        validation=result.validation,
        archived_market_report=result.archived_market_report,
    )


@router.post("/chat/stream")
async def short_term_chat_stream(request: ShortTermChatRequest):
    _ensure_llm_ready()
    sid = normalize_session_id(request.session_id)
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue = asyncio.Queue()

    def progress_callback(event: dict):
        if event.get("type") in ("tool_start", "tool_done"):
            tool = event.get("tool", "")
            event["display_name"] = TOOL_DISPLAY_NAMES.get(tool, tool)
        asyncio.run_coroutine_threadsafe(queue.put(event), loop)

    def run_sync():
        try:
            result = run_short_term_chat(
                request.message,
                session_id=sid,
                config=get_config(),
                progress_callback=progress_callback,
            )
            asyncio.run_coroutine_threadsafe(
                queue.put(
                    {
                        "type": "done",
                        "success": result.success,
                        "content": result.content,
                        "error": result.error,
                        "total_steps": result.total_steps,
                        "session_id": result.session_id,
                        "archived_report": result.archived_report,
                        "archived_market_report": result.archived_market_report,
                        "validation": result.validation,
                    }
                ),
                loop,
            )
        except Exception as exc:
            asyncio.run_coroutine_threadsafe(
                queue.put({"type": "error", "message": str(exc)}),
                loop,
            )

    cfg = get_config()
    agent_timeout = float(getattr(cfg, "short_term_agent_timeout_s", 180) or 180)
    if is_practice_recommendation_query(request.message) and getattr(
        cfg, "short_term_practice_staged_enabled", False
    ):
        agent_timeout = float(
            getattr(cfg, "short_term_practice_staged_timeout_s", 900) or 900
        )
    elif agent_timeout < 360:
        agent_timeout = 360.0
    stream_budget_s = max(agent_timeout * 1.25, 900.0)
    heartbeat_interval_s = 12.0

    async def event_generator():
        fut = loop.run_in_executor(None, run_sync)
        started = time.monotonic()
        try:
            while True:
                elapsed = time.monotonic() - started
                if elapsed >= stream_budget_s:
                    yield (
                        "data: "
                        + json.dumps(
                            {
                                "type": "error",
                                "message": f"对话超时（>{int(stream_budget_s)}s）",
                            },
                            ensure_ascii=False,
                        )
                        + "\n\n"
                    )
                    break
                try:
                    event = await asyncio.wait_for(
                        queue.get(),
                        timeout=heartbeat_interval_s,
                    )
                except asyncio.TimeoutError:
                    yield (
                        "data: "
                        + json.dumps(
                            {
                                "type": "heartbeat",
                                "message": "仍在运行，等待模型或工具响应…",
                                "elapsed_s": int(elapsed),
                            },
                            ensure_ascii=False,
                        )
                        + "\n\n"
                    )
                    continue
                yield "data: " + json.dumps(event, ensure_ascii=False) + "\n\n"
                if event.get("type") in ("done", "error"):
                    break
        finally:
            try:
                await asyncio.wait_for(fut, timeout=5.0)
            except Exception:
                pass

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
    )


@router.get("/chat/sessions", response_model=SessionsResponse)
async def list_sessions(limit: int = 50):
    from src.storage import get_db

    sessions = get_db().get_chat_sessions(limit=limit, session_prefix=SESSION_PREFIX.rstrip(":"))
    return SessionsResponse(sessions=sessions)


@router.get("/chat/sessions/{session_id}", response_model=SessionMessagesResponse)
async def get_session_messages(session_id: str, limit: int = 100):
    from src.storage import get_db

    sid = normalize_session_id(session_id)
    messages = get_db().get_conversation_messages(sid, limit=limit)
    return SessionMessagesResponse(session_id=sid, messages=messages)


@router.delete("/chat/sessions/{session_id}")
async def delete_session(session_id: str):
    from src.storage import get_db

    sid = normalize_session_id(session_id)
    count = get_db().delete_conversation_session(sid)
    return {"deleted": count}


@router.post("/chat/new")
async def new_session():
    return {"session_id": f"{SESSION_PREFIX}{uuid.uuid4()}"}
