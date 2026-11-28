"""
User persistence helpers for MongoDB (`users` collection).
"""

from datetime import datetime, timezone

from bson import ObjectId
from pymongo import ReturnDocument

from app.db.mongo import (
    agent_runs_col,
    audit_log_col,
    conversations_col,
    get_async_db,
    messages_col,
    users_col,
)


def _normalize_id(user_id: str | ObjectId) -> ObjectId | str:
    """Convert a 24-char hex user_id string to ObjectId when valid."""
    if isinstance(user_id, ObjectId):
        return user_id
    if isinstance(user_id, str) and ObjectId.is_valid(user_id):
        return ObjectId(user_id)
    return user_id


async def upsert_user(
    email: str,
    name: str,
    access_enc: bytes,
    refresh_enc: bytes | None,
    expiry: datetime | None,
) -> dict:
    """Insert or update a user with Fernet-encrypted Google OAuth tokens.

    Clears `needs_reauth` on login and never overwrites an existing
    `encrypted_refresh_token` when Google omits a refresh token (`None`).
    """
    now = datetime.now(timezone.utc)
    set_fields: dict = {
        "email": email,
        "name": name,
        "encrypted_access_token": access_enc,
        "token_expiry": expiry,
        "needs_reauth": False,
        "updated_at": now,
    }
    if refresh_enc is not None:
        set_fields["encrypted_refresh_token"] = refresh_enc

    return await users_col().find_one_and_update(
        {"email": email},
        {
            "$set": set_fields,
            "$setOnInsert": {"created_at": now},
        },
        upsert=True,
        return_document=ReturnDocument.AFTER,
    )


async def update_access_token(
    user_id: str | ObjectId,
    access_enc: bytes,
    expiry: datetime | None,
) -> None:
    """Persist a refreshed encrypted access token and expiry for *user_id*."""
    now = datetime.now(timezone.utc)
    await users_col().update_one(
        {"_id": _normalize_id(user_id)},
        {
            "$set": {
                "encrypted_access_token": access_enc,
                "token_expiry": expiry,
                "needs_reauth": False,
                "updated_at": now,
            }
        },
    )


async def mark_needs_reauth(user_id: str | ObjectId) -> None:
    """Flag *user_id* as needing Google re-authentication."""
    now = datetime.now(timezone.utc)
    await users_col().update_one(
        {"_id": _normalize_id(user_id)},
        {
            "$set": {
                "needs_reauth": True,
                "updated_at": now,
            }
        },
    )


async def get_user_by_id(user_id: str | ObjectId) -> dict | None:
    """Load a user document by `_id`, returning None if missing."""
    if not user_id:
        return None
    return await users_col().find_one({"_id": _normalize_id(user_id)})


async def delete_user_completely(user_id: str | ObjectId) -> None:
    """Delete a user and every related record across app & LangGraph collections."""
    user_oid = _normalize_id(user_id)
    user_id_variants = list({user_oid, str(user_oid)})

    db = get_async_db()
    conv_docs = (
        await conversations_col()
        .find({"user_id": {"$in": user_id_variants}}, {"_id": 1})
        .to_list(length=None)
    )
    conv_ids = [doc["_id"] for doc in conv_docs]
    thread_ids = [str(cid) for cid in conv_ids]

    if conv_ids:
        await messages_col().delete_many({"conversation_id": {"$in": conv_ids}})
        await agent_runs_col().delete_many(
            {
                "$or": [
                    {"user_id": {"$in": user_id_variants}},
                    {"conversation_id": {"$in": conv_ids}},
                ]
            }
        )
    else:
        await agent_runs_col().delete_many(
            {"user_id": {"$in": user_id_variants}}
        )

    if thread_ids:
        await db["langgraph_checkpoints"].delete_many(
            {"thread_id": {"$in": thread_ids}}
        )
        await db["langgraph_checkpoint_writes"].delete_many(
            {"thread_id": {"$in": thread_ids}}
        )

    await audit_log_col().delete_many({"user_id": {"$in": user_id_variants}})
    await conversations_col().delete_many({"user_id": {"$in": user_id_variants}})
    await users_col().delete_one({"_id": user_oid})
