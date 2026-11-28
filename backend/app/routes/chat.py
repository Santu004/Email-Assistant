"""
Streaming Chat API endpoints (`POST /chat`, `POST /chat/resume`) using SSE.
"""

import asyncio
import json
import logging
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from pydantic import BaseModel, field_validator

from app.agent.graph import (
    RISKY_TOOLS,
    apply_approval_decision,
    build_agent,
    get_pending_action,
    make_agent_config,
)
from app.agent.llm import get_llm
from app.auth.deps import current_user
from app.auth.google_oauth import get_credentials
from app.core.rate_limit import check_rate_limit as rate_limit
from app.db.chats import (
    create_conversation,
    delete_message_sync,
    get_conversation,
    log_agent_run_sync,
    save_message_sync,
)
from app.gmail.tools import make_tools

logger = logging.getLogger(__name__)

chat_router = APIRouter(prefix="/chat", tags=["chat"])

_MAX_TOOL_RESULT_CHARS = 2000

_SSE_HEADERS = {
    "Cache-Control": "no-cache, no-transform",
    "X-Accel-Buffering": "no",
    "Connection": "keep-alive",
}


class ChatIn(BaseModel):
    conversation_id: str | None = None
    message: str

    @field_validator("message")
    @classmethod
    def _validate_non_empty(cls, value: str) -> str:
        if not value or not value.strip():
            raise ValueError("Message cannot be empty")
        return value


class ResumeIn(BaseModel):
    conversation_id: str
    decision: Literal["approve", "edit", "reject"]
    edited_args: dict | None = None
    tool_call_id: str | None = None


def sse(event: str, data: dict) -> str:
    """Format a Server-Sent Event frame."""
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


def run_stream(
    agent,
    inputs,
    config: dict,
    conv_id,
    user_id,
    user_msg_id=None,
):
    """Sync generator streaming LangGraph updates as SSE frames."""
    final_text = ""
    tool_log: list[dict] = []
    pending_produced = False

    try:
        for update in agent.stream(inputs, config, stream_mode="updates"):
            for node_name, node_output in update.items():
                if node_name == "agent":
                    for msg in node_output.get("messages") or []:
                        if not isinstance(msg, AIMessage):
                            continue
                        tool_calls = getattr(msg, "tool_calls", None) or []
                        if tool_calls:
                            for tc in tool_calls:
                                if tc.get("name") not in RISKY_TOOLS:
                                    yield sse(
                                        "tool_call",
                                        {
                                            "id": tc.get("id", ""),
                                            "name": tc.get("name", ""),
                                            "args": tc.get("args") or {},
                                        },
                                    )
                        elif msg.content:
                            text = (
                                msg.content
                                if isinstance(msg.content, str)
                                else str(msg.content)
                            )
                            final_text = text
                            yield sse("message", {"text": text})

                elif node_name == "execute_tools":
                    for msg in node_output.get("messages") or []:
                        if not isinstance(msg, ToolMessage):
                            continue
                        tool_name = getattr(msg, "name", "") or ""
                        result_str = (
                            msg.content
                            if isinstance(msg.content, str)
                            else str(msg.content)
                        )
                        tool_log.append(
                            {
                                "name": tool_name,
                                "result": result_str[:_MAX_TOOL_RESULT_CHARS],
                            }
                        )
                        yield sse("tool_result", {"name": tool_name})

        pending = get_pending_action(agent, config)
        if pending is not None:
            pending_produced = True
            yield sse("pending_action", {"tool_calls": pending["tool_calls"]})
            log_agent_run_sync(user_id, conv_id, status="paused")
        else:
            log_agent_run_sync(user_id, conv_id, status="completed")

        if final_text or tool_log:
            save_message_sync(
                conv_id,
                role="assistant",
                content=final_text,
                tool_calls=tool_log or None,
            )
    except Exception as exc:
        logger.exception(
            "Streaming agent error for conversation %s", str(conv_id)
        )
        try:
            log_agent_run_sync(user_id, conv_id, status="error", error=str(exc))
        except Exception:
            logger.exception("Failed to persist error agent run")

        if not pending_produced:
            try:
                pending_produced = get_pending_action(agent, config) is not None
            except Exception:
                pass

        if user_msg_id is not None and not final_text and not pending_produced:
            try:
                delete_message_sync(user_msg_id)
            except Exception:
                logger.exception("Failed to clean up orphaned user message")

        if final_text or tool_log:
            try:
                save_message_sync(
                    conv_id,
                    role="assistant",
                    content=final_text,
                    tool_calls=tool_log or None,
                )
            except Exception:
                logger.exception("Failed to persist partial assistant message")
        yield sse(
            "error",
            {"message": "Something went wrong while processing your request."},
        )
    finally:
        yield sse("done", {})


@chat_router.post("")
async def chat(
    body: ChatIn,
    user: dict = Depends(current_user),
):
    """Send a user message and stream the agent's execution via SSE."""
    await rate_limit(str(user["_id"]))

    conv = None
    if body.conversation_id is not None:
        conv = await get_conversation(body.conversation_id, user["_id"])
        if not conv:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Conversation not found",
            )

    creds = await get_credentials(user)
    tools = make_tools(creds)
    agent = build_agent(
        tools,
        get_llm(),
        user["email"],
        user_id=str(user["_id"]),
    )

    if conv is not None:
        existing_config = make_agent_config(str(conv["_id"]))
        pending = await asyncio.to_thread(
            get_pending_action, agent, existing_config
        )
        if pending is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="pending_approval_required",
            )
        title = conv.get("title", "New chat")
    else:
        title = body.message.strip()[:60]
        conv = await create_conversation(user["_id"], title=title)

    conv_id = conv["_id"]
    config = make_agent_config(str(conv_id))
    user_msg_id = await asyncio.to_thread(
        save_message_sync, conv_id, "user", body.message
    )

    def event_stream():
        yield sse("conversation", {"id": str(conv_id), "title": title})
        yield from run_stream(
            agent,
            {"messages": [HumanMessage(content=body.message)]},
            config,
            conv_id,
            user["_id"],
            user_msg_id=user_msg_id,
        )

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers=_SSE_HEADERS,
    )


@chat_router.post("/resume")
async def chat_resume(
    body: ResumeIn,
    user: dict = Depends(current_user),
):
    """Resume a paused conversation after an approve/edit/reject decision."""
    await rate_limit(str(user["_id"]))

    conv = await get_conversation(body.conversation_id, user["_id"])
    if not conv:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation not found",
        )

    creds = await get_credentials(user)
    tools = make_tools(creds)
    agent = build_agent(
        tools,
        get_llm(),
        user["email"],
        user_id=str(user["_id"]),
    )
    config = make_agent_config(str(conv["_id"]))

    try:
        await asyncio.to_thread(
            apply_approval_decision,
            agent,
            config,
            tools,
            decision=body.decision,
            edited_args=body.edited_args,
            tool_call_id=body.tool_call_id,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    return StreamingResponse(
        run_stream(agent, None, config, conv["_id"], user["_id"]),
        media_type="text/event-stream",
        headers=_SSE_HEADERS,
    )
