#!/usr/bin/env python3
"""
Step 4 Live Gmail Verification Script
=====================================
Loads your stored user from MongoDB, obtains (and auto-refreshes if needed)
Google OAuth credentials via `get_credentials(user)`, builds `make_tools(creds)`,
and executes a real `search_emails` query (`"is:unread"`, `max_results=3`).

Run from the repo root (or backend/):
    python backend/scripts/test_gmail_live.py
    python backend/scripts/test_gmail_live.py --email you@gmail.com
"""

import argparse
import asyncio
import json
import sys
from pathlib import Path

from dotenv import load_dotenv

_BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

# Load backend/.env before importing Settings so running from repo root works.
load_dotenv(_BACKEND_DIR / ".env")

from fastapi import HTTPException

from app.auth.google_oauth import get_credentials
from app.db.mongo import close_clients, users_col
from app.gmail.tools import make_tools


async def main(email: str | None = None) -> int:
    try:
        query = {"email": email} if email else {}
        user = await users_col().find_one(query, sort=[("updated_at", -1)])
        if not user:
            target = email or "any user"
            print(
                f"No stored user found in MongoDB for {target}. "
                "Log in via /auth/login first."
            )
            return 1

        print(f"Loaded user: {user['email']}")

        try:
            creds = await get_credentials(user)
        except HTTPException as exc:
            print(
                f"Failed to load valid Google credentials ({exc.status_code}: "
                f"{exc.detail}). Please reconnect Google via /auth/login."
            )
            return 1

        tools = make_tools(creds)
        search_tool = next(t for t in tools if t.name == "search_emails")

        print('Running search_emails(query="is:unread", max_results=3)...')
        raw_result = await asyncio.to_thread(
            search_tool.invoke, {"query": "is:unread", "max_results": 3}
        )

        try:
            parsed = json.loads(raw_result)
            print(json.dumps(parsed, indent=2, ensure_ascii=False))
        except json.JSONDecodeError:
            print(raw_result)

        return 0
    finally:
        await close_clients()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Live Gmail search_emails test")
    parser.add_argument(
        "--email",
        default=None,
        help="Optional user email to select from MongoDB `users` collection.",
    )
    args = parser.parse_args()
    raise SystemExit(asyncio.run(main(email=args.email)))
