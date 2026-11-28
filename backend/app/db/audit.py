"""
Synchronous audit logging helper for sensitive agent actions (`audit_log` collection).
"""

from datetime import datetime, timezone

from app.db.mongo import get_sync_db


def log_audit_sync(
    user_id: str | None,
    action: str,
    payload: dict,
    status: str = "executed",
) -> dict:
    """Insert an audit entry into `audit_log` with a naive UTC timestamp."""
    doc = {
        "user_id": user_id,
        "action": action,
        "payload": payload,
        "status": status,
        "created_at": datetime.now(timezone.utc).replace(tzinfo=None),
    }
    get_sync_db()["audit_log"].insert_one(doc)
    return doc
