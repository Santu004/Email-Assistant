#!/usr/bin/env python3
"""
Step 5 End-to-End Agent Script
==============================
1. Loads the stored test user from MongoDB and resolves Gmail credentials.
2. Builds `make_tools(creds)`, `get_llm()`, and `build_agent(...)`.
3. Turn 1: Invokes the agent with "Summarize my unread emails from the last 2 days"
   using `make_agent_config("step5-e2e-test")`, printing every tool call made and
   the final assistant summary.
4. Turn 2: Runs a follow-up on the SAME `thread_id` ("Which of those looks most urgent?")
   to verify MongoDB conversation memory (`langgraph_checkpoints`) persists across turns.

Run from repo root:
    python backend/scripts/test_agent_e2e.py
    python backend/scripts/test_agent_e2e.py --email you@gmail.com
"""

import argparse
import asyncio
import sys
from pathlib import Path

from dotenv import load_dotenv

_BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

# Load backend/.env before importing Settings so running from repo root works.
load_dotenv(_BACKEND_DIR / ".env")

from fastapi import HTTPException
from langchain_core.messages import AIMessage, HumanMessage

from app.agent.graph import build_agent, make_agent_config
from app.agent.llm import get_llm
from app.auth.google_oauth import get_credentials
from app.db.mongo import close_clients, users_col
from app.gmail.tools import make_tools


def _print_turn_trace(turn_label: str, new_messages: list) -> None:
    print(f"\n── {turn_label} ──")
    tool_call_count = 0
    for msg in new_messages:
        if isinstance(msg, AIMessage) and getattr(msg, "tool_calls", None):
            for tc in msg.tool_calls:
                tool_call_count += 1
                print(f"  [Tool Call #{tool_call_count}] {tc['name']}({tc['args']})")

    if tool_call_count == 0:
        print("  (No tool calls made on this turn)")

    final_msg = new_messages[-1]
    print(f"\nAssistant:\n{final_msg.content}\n")


async def _load_user_and_creds(email: str | None):
    query = {"email": email} if email else {}
    user = await users_col().find_one(query, sort=[("updated_at", -1)])
    if not user:
        target = email or "any user"
        raise RuntimeError(
            f"No stored user found in MongoDB for {target}. "
            "Log in via /auth/login first."
        )
    creds = await get_credentials(user)
    return user, creds


async def main(email: str | None = None, thread_id: str = "step5-e2e-test") -> int:
    try:
        try:
            user, creds = await _load_user_and_creds(email)
        except RuntimeError as exc:
            print(f"❌ {exc}")
            return 1
        except HTTPException as exc:
            print(
                f"❌ Failed to load Google credentials ({exc.status_code}: "
                f"{exc.detail}). Reconnect Google via /auth/login."
            )
            return 1

        print(f"Loaded user: {user['email']} | thread_id: {thread_id}")

        tools = make_tools(creds)
        llm = get_llm()
        agent = build_agent(tools, llm, user["email"])
        config = make_agent_config(thread_id)

        def _run_two_turns():
            existing = agent.get_state(config)
            start_idx = len(existing.values.get("messages", []))

            prompt_1 = "Summarize my unread emails from the last 2 days"
            print(f"\nUser (Turn 1): {prompt_1}")
            res_1 = agent.invoke(
                {"messages": [HumanMessage(content=prompt_1)]},
                config=config,
            )
            _print_turn_trace("Turn 1 Trace", res_1["messages"][start_idx:])

            turn2_start = len(res_1["messages"])
            prompt_2 = "Which of those looks most urgent?"
            print(f"User (Turn 2): {prompt_2}")
            res_2 = agent.invoke(
                {"messages": [HumanMessage(content=prompt_2)]},
                config=config,
            )
            _print_turn_trace("Turn 2 Trace", res_2["messages"][turn2_start:])

            persisted = agent.get_state(config)
            print(
                f"Persisted messages in MongoDB checkpointer for '{thread_id}': "
                f"{len(persisted.values.get('messages', []))}"
            )

        await asyncio.to_thread(_run_two_turns)
        return 0
    finally:
        await close_clients()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Step 5 E2E Agent Test")
    parser.add_argument(
        "--email",
        default=None,
        help="Optional user email to select from MongoDB `users` collection.",
    )
    parser.add_argument(
        "--thread-id",
        default="step5-e2e-test",
        help="LangGraph thread_id for checkpoint persistence.",
    )
    args = parser.parse_args()
    raise SystemExit(
        asyncio.run(main(email=args.email, thread_id=args.thread_id))
    )
