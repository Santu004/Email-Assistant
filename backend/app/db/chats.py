"""
Async (Motor) and sync (PyMongo) helpers for conversations, messages, and agent runs.
"""

from datetime import datetime, timezone

from bson import ObjectId

from app.db.mongo import (
    agent_runs_col,
    conversations_col,
    get_async_db,
    get_sync_db,
    messages_col,
)


def _now_naive_utc() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _to_object_id(value: ObjectId | str) -> ObjectId:
    if isinstance(value, ObjectId):
        return value
    return ObjectId(value)


# ═══════════════════════════════════════════════════════════════════
# Async helpers (FastAPI routes)
# ═══════════════════════════════════════════════════════════════════


async def create_conversation(user_id, title: str = "New chat") -> dict:
    """Create and return a new conversation owned by *user_id*."""
    doc = {
        "user_id": user_id,
        "title": title,
        "created_at": _now_naive_utc(),
    }
    res = await conversations_col().insert_one(doc)
    doc["_id"] = res.inserted_id
    return doc


async def list_conversations(user_id, limit: int = 50) -> list[dict]:
    """List conversations owned by *user_id*, newest first."""
    cursor = (
        conversations_col()
        .find({"user_id": user_id})
        .sort([("created_at", -1), ("_id", -1)])
        .limit(limit)
    )
    return await cursor.to_list(length=limit)


async def get_conversation(conversation_id: str, user_id) -> dict | None:
    """Return a conversation if *conversation_id* is a valid ObjectId owned by *user_id*."""
    if not conversation_id or not ObjectId.is_valid(conversation_id):
        return None
    return await conversations_col().find_one(
        {"_id": ObjectId(conversation_id), "user_id": user_id}
    )


async def list_messages(conversation_id: ObjectId) -> list[dict]:
    """List messages for *conversation_id*, oldest first."""
    conv_oid = (
        _to_object_id(conversation_id)
        if not isinstance(conversation_id, ObjectId)
        and ObjectId.is_valid(str(conversation_id))
        else conversation_id
    )
    cursor = (
        messages_col()
        .find({"conversation_id": conv_oid})
        .sort([("created_at", 1), ("_id", 1)])
    )
    return await cursor.to_list(length=None)


async def delete_conversation(conversation_id: str, user_id) -> bool:
    """Atomically verify ownership and delete conversation + messages + runs + checkpoints."""
    if not conversation_id or not ObjectId.is_valid(conversation_id):
        return False

    conv_oid = ObjectId(conversation_id)
    deleted = await conversations_col().find_one_and_delete(
        {"_id": conv_oid, "user_id": user_id}
    )
    if deleted is None:
        return False

    await messages_col().delete_many({"conversation_id": conv_oid})
    await agent_runs_col().delete_many({"conversation_id": conv_oid})

    db = get_async_db()
    thread_id = str(conv_oid)
    await db["langgraph_checkpoints"].delete_many({"thread_id": thread_id})
    await db["langgraph_checkpoint_writes"].delete_many({"thread_id": thread_id})
    return True


# ═══════════════════════════════════════════════════════════════════
# Sync helpers (called from sync SSE generator / LangGraph threadpool)
# ═══════════════════════════════════════════════════════════════════


def save_message_sync(
    conversation_id: ObjectId,
    role: str,
    content: str,
    tool_calls: list | None = None,
) -> ObjectId:
    """Persist a conversation message synchronously via PyMongo and return its `_id`."""
    doc = {
        "conversation_id": conversation_id,
        "role": role,
        "content": content,
        "tool_calls": tool_calls if tool_calls is not None else [],
        "created_at": _now_naive_utc(),
    }
    res = get_sync_db()["messages"].insert_one(doc)
    return res.inserted_id


def delete_message_sync(message_id: ObjectId | str) -> bool:
    """Delete a single message document by `_id` synchronously."""
    if not message_id:
        return False
    msg_oid = (
        _to_object_id(message_id)
        if isinstance(message_id, str) and ObjectId.is_valid(message_id)
        else message_id
    )
    res = get_sync_db()["messages"].delete_one({"_id": msg_oid})
    return res.deleted_count > 0


def log_agent_run_sync(
    user_id,
    conversation_id: ObjectId,
    status: str,
    error: str | None = None,
) -> dict:
    """Record an agent run status synchronously in `agent_runs`."""
    doc = {
        "user_id": user_id,
        "conversation_id": conversation_id,
        "status": status,
        "error": error,
        "created_at": _now_naive_utc(),
    }
    res = get_sync_db()["agent_runs"].insert_one(doc)
    doc["_id"] = res.inserted_id
    return doc
