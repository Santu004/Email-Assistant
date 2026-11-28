"""
Conversation CRUD endpoints (`GET /conversations`, `GET /conversations/{id}`, `DELETE /conversations/{id}`).
"""

import asyncio
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status

from app.agent.graph import get_pending_action_by_thread
from app.auth.deps import current_user
from app.db.chats import delete_conversation, get_conversation, list_conversations, list_messages

conversations_router = APIRouter(prefix="/conversations", tags=["conversations"])


def _iso_utc(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


@conversations_router.get("")
async def get_conversations(user: dict = Depends(current_user)):
    """Return the signed-in user's conversations, newest first."""
    convs = await list_conversations(user["_id"])
    return {
        "conversations": [
            {
                "id": str(c["_id"]),
                "title": c.get("title", "New chat"),
                "created_at": _iso_utc(c.get("created_at")),
            }
            for c in convs
        ]
    }


@conversations_router.get("/{conversation_id}")
async def get_conversation_detail(
    conversation_id: str,
    user: dict = Depends(current_user),
):
    """Return a conversation's messages and any pending approval action."""
    conv = await get_conversation(conversation_id, user["_id"])
    if not conv:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation not found",
        )

    messages = await list_messages(conv["_id"])
    pending_action = await asyncio.to_thread(
        get_pending_action_by_thread, str(conv["_id"])
    )

    return {
        "id": str(conv["_id"]),
        "title": conv.get("title", "New chat"),
        "created_at": _iso_utc(conv.get("created_at")),
        "messages": [
            {
                "id": str(m["_id"]),
                "role": m["role"],
                "content": m.get("content", ""),
                "tool_calls": m.get("tool_calls") or [],
                "created_at": _iso_utc(m.get("created_at")),
            }
            for m in messages
        ],
        "pending_action": pending_action,
    }


@conversations_router.delete("/{conversation_id}")
async def remove_conversation(
    conversation_id: str,
    user: dict = Depends(current_user),
):
    """Delete an owned conversation along with its messages, runs, and checkpoints."""
    deleted = await delete_conversation(conversation_id, user["_id"])
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation not found",
        )
    return {"ok": True}
