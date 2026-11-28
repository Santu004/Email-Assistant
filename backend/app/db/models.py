"""
MongoDB collection helpers and document schemas.

Collections:
  - users           : Google OAuth users + encrypted tokens
  - conversations   : Chat conversation threads per user
  - messages        : Individual messages within a conversation
  - agent_runs      : Agent invocation logs (debugging / cost tracking)
"""

import uuid
from datetime import datetime, timezone
from app.db.session import get_database


# ── Helper: generate string UUIDs for _id ──

def new_id() -> str:
    return str(uuid.uuid4())


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


# ── Collection accessors ──

def users_collection():
    return get_database()["users"]


def conversations_collection():
    return get_database()["conversations"]


def messages_collection():
    return get_database()["messages"]


def agent_runs_collection():
    return get_database()["agent_runs"]


# ── Document factories (define the shape of each document) ──

def make_user_doc(
    email: str,
    name: str = "",
    encrypted_access_token: bytes | None = None,
    encrypted_refresh_token: bytes | None = None,
    token_expiry: datetime | None = None,
) -> dict:
    return {
        "_id": new_id(),
        "email": email,
        "name": name,
        "encrypted_access_token": encrypted_access_token,
        "encrypted_refresh_token": encrypted_refresh_token,
        "token_expiry": token_expiry,
        "created_at": utc_now(),
    }


def make_conversation_doc(user_id: str, title: str = "") -> dict:
    return {
        "_id": new_id(),
        "user_id": user_id,
        "title": title,
        "created_at": utc_now(),
    }


def make_message_doc(
    conversation_id: str,
    role: str,
    content: str = "",
    tool_calls: dict | list | None = None,
) -> dict:
    return {
        "_id": new_id(),
        "conversation_id": conversation_id,
        "role": role,  # "user", "assistant", "tool"
        "content": content,
        "tool_calls": tool_calls,
        "created_at": utc_now(),
    }


def make_agent_run_doc(
    conversation_id: str,
    user_id: str,
    input_text: str = "",
    output_text: str = "",
    tool_calls: dict | list | None = None,
    latency_ms: float | None = None,
    token_usage: dict | None = None,
) -> dict:
    return {
        "_id": new_id(),
        "conversation_id": conversation_id,
        "user_id": user_id,
        "input_text": input_text,
        "output_text": output_text,
        "tool_calls": tool_calls,
        "latency_ms": latency_ms,
        "token_usage": token_usage,
        "created_at": utc_now(),
    }


async def ensure_indexes():
    """Create MongoDB indexes for performance. Call once at app startup."""
    await users_collection().create_index("email", unique=True)
    await conversations_collection().create_index("user_id")
    await messages_collection().create_index("conversation_id")
    await agent_runs_collection().create_index("conversation_id")
    await agent_runs_collection().create_index("user_id")
