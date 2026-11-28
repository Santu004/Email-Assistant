"""
MongoDB connection helpers.

Provides:
  - AsyncIOMotorClient  → used by FastAPI async endpoints (via Motor)
  - MongoClient (sync)  → used by LangGraph's sync MongoDBSaver checkpointer
  - ensure_indexes()    → creates all required indexes at startup
"""

from motor.motor_asyncio import AsyncIOMotorClient
from pymongo import MongoClient

from app.core.config import settings

# ── Async client (FastAPI via Motor) ───────────────────────────────

_async_client: AsyncIOMotorClient | None = None


def get_async_client() -> AsyncIOMotorClient:
    global _async_client
    if _async_client is None:
        _async_client = AsyncIOMotorClient(settings.MONGODB_URI)
    return _async_client


def get_async_db():
    """Return the async database handle (name from the URI)."""
    return get_async_client().get_default_database()


# ── Sync client (LangGraph checkpointer) ───────────────────────────

_sync_client: MongoClient | None = None


def get_sync_client() -> MongoClient:
    global _sync_client
    if _sync_client is None:
        _sync_client = MongoClient(settings.MONGODB_URI)
    return _sync_client


def get_sync_db():
    """Return the sync database handle (name from the URI)."""
    return get_sync_client().get_default_database()


# ── Collection accessors (async) ───────────────────────────────────

def users_col():
    return get_async_db()["users"]

def conversations_col():
    return get_async_db()["conversations"]

def messages_col():
    return get_async_db()["messages"]

def agent_runs_col():
    return get_async_db()["agent_runs"]

def audit_log_col():
    return get_async_db()["audit_log"]

def oauth_states_col():
    return get_async_db()["oauth_states"]


# ── Indexes ────────────────────────────────────────────────────────

async def ensure_indexes() -> None:
    """Create all required MongoDB indexes. Idempotent — safe to call on
    every startup."""

    # users: unique email
    await users_col().create_index("email", unique=True)

    # conversations: look up by user
    await conversations_col().create_index("user_id")

    # messages: look up by conversation
    await messages_col().create_index("conversation_id")

    # agent_runs: look up by conversation and by user
    await agent_runs_col().create_index("conversation_id")
    await agent_runs_col().create_index("user_id")

    # audit_log: look up by user and by timestamp
    await audit_log_col().create_index("user_id")
    await audit_log_col().create_index("created_at")

    # oauth_states: unique state token + 10-minute TTL auto-cleanup
    await oauth_states_col().create_index("state", unique=True)
    await oauth_states_col().create_index(
        "created_at", expireAfterSeconds=600  # 10 minutes
    )


# ── Cleanup ────────────────────────────────────────────────────────

async def close_clients() -> None:
    """Close both Mongo clients. Call on app shutdown."""
    global _async_client, _sync_client
    if _async_client is not None:
        _async_client.close()
        _async_client = None
    if _sync_client is not None:
        _sync_client.close()
        _sync_client = None
