"""
Integration & API tests for Step 7 — Chat API (SSE Streaming + Conversation CRUD).

Covers every Step 7 "Done when" check:
  1. SSE event order on POST /chat: conversation -> tool_call -> tool_result -> message -> done
  2. Risky tool emits pending_action + done, and POST /chat while paused returns 409
  3. POST /chat/resume with approve, edit, and reject streams cleanly; /resume when
     not paused returns 400
  4. Cross-user ownership isolation: User B receives 404 on User A's conversations,
     delete, follow-up /chat, and /chat/resume (plus invalid ObjectId returns 404)
  5. GET /conversations/{id} returns saved messages + active pending_action without
     needing Google OAuth credentials
  6. DELETE /conversations/{id} deletes conversation, messages, agent_runs,
     langgraph_checkpoints, and langgraph_checkpoint_writes rows
  7. Per-user rate limit returns 429 on POST /chat and POST /chat/resume
  8. Blank message rejected (422) and stream exceptions emit sanitized error + done

Run from backend/:
    pytest tests/test_chat_api.py -v
"""

import base64
import email.policy
import json
import sys
import uuid
from email.parser import BytesParser
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio
from bson import ObjectId
from cryptography.fernet import Fernet
from dotenv import load_dotenv
from httpx import ASGITransport, AsyncClient
from langchain_core.messages import AIMessage

_BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

load_dotenv(_BACKEND_DIR / ".env")

from app.core.security import create_session_token, encrypt_token
from app.db.mongo import get_async_db, get_sync_db, users_col
from app.db.users import upsert_user
from app.main import app

_FALLBACK_FERNET_KEY = Fernet.generate_key().decode()
_FALLBACK_JWT_SECRET = "test-chat-api-jwt-secret-at-least-32-chars!"


class FakeLLM:
    """Scripted LLM stub implementing bind_tools() and invoke()."""

    def __init__(self, steps: list):
        self._steps = list(steps)
        self._index = 0

    def bind_tools(self, tools):
        return self

    def invoke(self, messages):
        if self._index >= len(self._steps):
            raise AssertionError("FakeLLM ran out of scripted steps")
        step = self._steps[self._index]
        self._index += 1
        if isinstance(step, Exception):
            raise step
        return step


def _mock_gmail_service():
    service = MagicMock()
    messages_api = service.users.return_value.messages.return_value
    messages_api.list.return_value.execute.return_value = {
        "messages": [{"id": "m1", "threadId": "t1"}]
    }
    messages_api.get.return_value.execute.return_value = {
        "id": "m1",
        "threadId": "t1",
        "snippet": "Hello from Alice",
        "payload": {
            "headers": [
                {"name": "From", "value": "Alice <alice@example.com>"},
                {"name": "Subject", "value": "Status Update"},
                {"name": "Date", "value": "Sat, 28 Nov 2026 01:00:00 +0000"},
                {"name": "Message-ID", "value": "<m1@example.com>"},
            ]
        },
    }
    messages_api.send.return_value.execute.return_value = {
        "id": "sent-1",
        "threadId": "t1",
        "labelIds": ["SENT"],
    }
    messages_api.modify.return_value.execute.return_value = {
        "id": "m1",
        "labelIds": [],
    }
    return service


def _parse_sse(body: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    for chunk in body.strip().split("\n\n"):
        if not chunk.strip():
            continue
        event_name = None
        data_raw = None
        for line in chunk.splitlines():
            if line.startswith("event: "):
                event_name = line[len("event: "):]
            elif line.startswith("data: "):
                data_raw = line[len("data: "):]
        if event_name is not None and data_raw is not None:
            events.append((event_name, json.loads(data_raw)))
    return events


@pytest.fixture(autouse=True)
def _patch_security_settings():
    from app.core.config import settings
    import app.core.security as sec

    with (
        patch.object(settings, "TOKEN_ENCRYPTION_KEY", _FALLBACK_FERNET_KEY),
        patch.object(settings, "JWT_SECRET", _FALLBACK_JWT_SECRET),
        patch.object(settings, "JWT_EXPIRY_HOURS", 1),
        patch.object(settings, "BACKEND_URL", "http://localhost:8000"),
        patch.object(settings, "FRONTEND_URL", "http://localhost:3000"),
    ):
        sec._fernet = None
        yield
        sec._fernet = None


@pytest.fixture(autouse=True)
def _fake_redis(monkeypatch):
    """Dict-backed async Redis fake for isolated per-user rate limit tests."""
    store: dict[str, int] = {}

    class FakePipeline:
        def __init__(self):
            self._ops: list = []

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        def incr(self, key):
            self._ops.append(("incr", key))

        def expire(self, key, ttl):
            self._ops.append(("expire", key, ttl))

        async def execute(self):
            results = []
            for op in self._ops:
                if op[0] == "incr":
                    store[op[1]] = store.get(op[1], 0) + 1
                    results.append(store[op[1]])
                elif op[0] == "expire":
                    results.append(True)
            return results

    class FakeRedis:
        def pipeline(self, transaction=True):
            return FakePipeline()

    import app.core.rate_limit as rl

    monkeypatch.setattr(rl, "_redis", FakeRedis())
    return store


@pytest_asyncio.fixture(autouse=True)
async def _reset_motor_client():
    """Keep Motor AsyncIOMotorClient bound to the current test's event loop."""
    import app.db.mongo as mongo_mod

    if mongo_mod._async_client is not None:
        mongo_mod._async_client.close()
        mongo_mod._async_client = None
    yield
    if mongo_mod._async_client is not None:
        mongo_mod._async_client.close()
        mongo_mod._async_client = None


@pytest_asyncio.fixture()
async def test_users():
    """Create two isolated MongoDB users + session cookies and clean up everything."""
    suffix = uuid.uuid4().hex
    user_a = await upsert_user(
        email=f"step7-a-{suffix}@example.com",
        name="User A",
        access_enc=encrypt_token("access-a"),
        refresh_enc=encrypt_token("refresh-a"),
        expiry=None,
    )
    user_b = await upsert_user(
        email=f"step7-b-{suffix}@example.com",
        name="User B",
        access_enc=encrypt_token("access-b"),
        refresh_enc=encrypt_token("refresh-b"),
        expiry=None,
    )
    cookie_a = create_session_token(str(user_a["_id"]), user_a["email"])
    cookie_b = create_session_token(str(user_b["_id"]), user_b["email"])

    try:
        yield {
            "a": {"user": user_a, "cookies": {"session": cookie_a}},
            "b": {"user": user_b, "cookies": {"session": cookie_b}},
        }
    finally:
        db = get_async_db()
        user_ids = [user_a["_id"], user_b["_id"]]
        conv_docs = await db["conversations"].find(
            {"user_id": {"$in": user_ids}}
        ).to_list(length=None)
        conv_ids = [c["_id"] for c in conv_docs]
        thread_ids = [str(cid) for cid in conv_ids]

        if conv_ids:
            await db["messages"].delete_many({"conversation_id": {"$in": conv_ids}})
            await db["agent_runs"].delete_many({"conversation_id": {"$in": conv_ids}})
        if thread_ids:
            await db["langgraph_checkpoints"].delete_many(
                {"thread_id": {"$in": thread_ids}}
            )
            await db["langgraph_checkpoint_writes"].delete_many(
                {"thread_id": {"$in": thread_ids}}
            )

        await db["conversations"].delete_many({"user_id": {"$in": user_ids}})
        await db["audit_log"].delete_many(
            {"user_id": {"$in": [str(uid) for uid in user_ids]}}
        )
        await users_col().delete_many({"_id": {"$in": user_ids}})


class TestChatSSEAndCRUD:
    @pytest.mark.asyncio
    async def test_sse_event_order_and_persistence(self, test_users):
        service = _mock_gmail_service()
        llm = FakeLLM(
            [
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "call_search_1",
                            "name": "search_emails",
                            "args": {"query": "is:unread", "max_results": 3},
                            "type": "tool_call",
                        }
                    ],
                ),
                AIMessage(content="You have 1 unread email from Alice."),
            ]
        )

        with (
            patch(
                "app.routes.chat.get_credentials",
                new=AsyncMock(return_value=MagicMock()),
            ),
            patch("app.routes.chat.get_llm", return_value=llm),
            patch("app.gmail.tools.gmail_service", return_value=service),
        ):
            async with AsyncClient(
                transport=ASGITransport(app=app),
                base_url="http://testserver",
            ) as client:
                resp = await client.post(
                    "/chat",
                    json={"message": "Summarize my unread emails"},
                    cookies=test_users["a"]["cookies"],
                )

                assert resp.status_code == 200
                assert resp.headers["content-type"].startswith("text/event-stream")
                assert "no-cache" in resp.headers.get("cache-control", "")
                assert resp.headers.get("x-accel-buffering") == "no"

                events = _parse_sse(resp.text)
                assert [name for name, _ in events] == [
                    "conversation",
                    "tool_call",
                    "tool_result",
                    "message",
                    "done",
                ]
                conv_id = events[0][1]["id"]
                assert events[0][1]["title"] == "Summarize my unread emails"
                assert events[1][1]["name"] == "search_emails"
                assert events[2][1] == {"name": "search_emails"}
                assert (
                    events[3][1]["text"]
                    == "You have 1 unread email from Alice."
                )
                assert events[4][1] == {}

                # GET /conversations lists it, GET /conversations/{id} loads messages
                list_resp = await client.get(
                    "/conversations",
                    cookies=test_users["a"]["cookies"],
                )
                assert list_resp.status_code == 200
                convs = list_resp.json()["conversations"]
                assert any(c["id"] == conv_id for c in convs)

                detail_resp = await client.get(
                    f"/conversations/{conv_id}",
                    cookies=test_users["a"]["cookies"],
                )
                assert detail_resp.status_code == 200
                detail = detail_resp.json()
                assert detail["id"] == conv_id
                assert detail["pending_action"] is None
                assert len(detail["messages"]) == 2
                assert detail["messages"][0]["role"] == "user"
                assert detail["messages"][1]["role"] == "assistant"
                assert (
                    detail["messages"][1]["content"]
                    == "You have 1 unread email from Alice."
                )
                assert detail["messages"][1]["tool_calls"][0]["name"] == "search_emails"

    @pytest.mark.asyncio
    async def test_risky_tool_emits_pending_action_and_409_blocks_followup_chat(
        self, test_users
    ):
        service = _mock_gmail_service()
        send_api = service.users.return_value.messages.return_value.send
        llm = FakeLLM(
            [
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "call_send_1",
                            "name": "send_email",
                            "args": {
                                "to": "bob@example.com",
                                "subject": "Project Plan",
                                "body": "Ready to review.",
                            },
                            "type": "tool_call",
                        }
                    ],
                )
            ]
        )

        with (
            patch(
                "app.routes.chat.get_credentials",
                new=AsyncMock(return_value=MagicMock()),
            ),
            patch("app.routes.chat.get_llm", return_value=llm),
            patch("app.gmail.tools.gmail_service", return_value=service),
        ):
            async with AsyncClient(
                transport=ASGITransport(app=app),
                base_url="http://testserver",
            ) as client:
                resp = await client.post(
                    "/chat",
                    json={"message": "Send project plan to Bob"},
                    cookies=test_users["a"]["cookies"],
                )
                assert resp.status_code == 200
                events = _parse_sse(resp.text)
                assert [name for name, _ in events] == [
                    "conversation",
                    "pending_action",
                    "done",
                ]
                assert send_api.call_count == 0
                conv_id = events[0][1]["id"]
                assert events[1][1]["tool_calls"][0]["name"] == "send_email"

                # GET /conversations/{id} restores pending_action without calling OAuth/LLM
                detail_resp = await client.get(
                    f"/conversations/{conv_id}",
                    cookies=test_users["a"]["cookies"],
                )
                assert detail_resp.status_code == 200
                pending = detail_resp.json()["pending_action"]
                assert pending is not None
                assert pending["tool_calls"][0]["args"]["to"] == "bob@example.com"

                # Follow-up POST /chat while approval is pending returns HTTP 409
                blocked_resp = await client.post(
                    "/chat",
                    json={
                        "conversation_id": conv_id,
                        "message": "Also check unread mail",
                    },
                    cookies=test_users["a"]["cookies"],
                )
                assert blocked_resp.status_code == 409
                assert blocked_resp.json()["detail"] == "pending_approval_required"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("decision", ["approve", "edit", "reject"])
    async def test_resume_approve_edit_reject_and_400_when_not_pending(
        self, test_users, decision
    ):
        service = _mock_gmail_service()
        send_api = service.users.return_value.messages.return_value.send

        llm = FakeLLM(
            [
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "call_send_resume",
                            "name": "send_email",
                            "args": {
                                "to": "bob@example.com",
                                "subject": "Original",
                                "body": "Original body",
                            },
                            "type": "tool_call",
                        }
                    ],
                ),
                AIMessage(content=f"Done with decision={decision}"),
            ]
        )

        with (
            patch(
                "app.routes.chat.get_credentials",
                new=AsyncMock(return_value=MagicMock()),
            ),
            patch("app.routes.chat.get_llm", return_value=llm),
            patch("app.gmail.tools.gmail_service", return_value=service),
        ):
            async with AsyncClient(
                transport=ASGITransport(app=app),
                base_url="http://testserver",
            ) as client:
                start_resp = await client.post(
                    "/chat",
                    json={"message": "Send email to Bob"},
                    cookies=test_users["a"]["cookies"],
                )
                conv_id = _parse_sse(start_resp.text)[0][1]["id"]

                payload: dict = {
                    "conversation_id": conv_id,
                    "decision": decision,
                }
                if decision == "edit":
                    # Invalid edit returns HTTP 400
                    bad_edit = await client.post(
                        "/chat/resume",
                        json={
                            "conversation_id": conv_id,
                            "decision": "edit",
                            "edited_args": {"subject": "Missing required to & body"},
                        },
                        cookies=test_users["a"]["cookies"],
                    )
                    assert bad_edit.status_code == 400

                    payload["edited_args"] = {
                        "to": "bob@example.com",
                        "subject": "Edited Subject",
                        "body": "Edited Body",
                    }

                resume_resp = await client.post(
                    "/chat/resume",
                    json=payload,
                    cookies=test_users["a"]["cookies"],
                )
                assert resume_resp.status_code == 200
                resume_events = _parse_sse(resume_resp.text)

                if decision in {"approve", "edit"}:
                    assert [name for name, _ in resume_events] == [
                        "tool_result",
                        "message",
                        "done",
                    ]
                    assert send_api.call_count == 1
                    if decision == "edit":
                        raw_b64 = send_api.call_args.kwargs["body"]["raw"]
                        parsed = BytesParser(
                            policy=email.policy.default
                        ).parsebytes(
                            base64.urlsafe_b64decode(raw_b64.encode("ascii"))
                        )
                        assert parsed["Subject"] == "Edited Subject"
                        assert parsed.get_content().strip() == "Edited Body"
                else:
                    assert [name for name, _ in resume_events] == [
                        "message",
                        "done",
                    ]
                    assert send_api.call_count == 0

                # Calling /chat/resume again when nothing is pending returns 400
                second_resume = await client.post(
                    "/chat/resume",
                    json={"conversation_id": conv_id, "decision": "approve"},
                    cookies=test_users["a"]["cookies"],
                )
                assert second_resume.status_code == 400

    @pytest.mark.asyncio
    async def test_cross_user_ownership_isolation_returns_404(self, test_users):
        service = _mock_gmail_service()
        llm = FakeLLM(
            [
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "call_send_iso",
                            "name": "send_email",
                            "args": {
                                "to": "bob@example.com",
                                "subject": "Private",
                                "body": "Secret",
                            },
                            "type": "tool_call",
                        }
                    ],
                )
            ]
        )

        with (
            patch(
                "app.routes.chat.get_credentials",
                new=AsyncMock(return_value=MagicMock()),
            ),
            patch("app.routes.chat.get_llm", return_value=llm),
            patch("app.gmail.tools.gmail_service", return_value=service),
        ):
            async with AsyncClient(
                transport=ASGITransport(app=app),
                base_url="http://testserver",
            ) as client:
                resp = await client.post(
                    "/chat",
                    json={"message": "Send private note"},
                    cookies=test_users["a"]["cookies"],
                )
                conv_id = _parse_sse(resp.text)[0][1]["id"]

                # User B cannot list, read, chat on, resume, or delete User A's chat
                b_cookies = test_users["b"]["cookies"]

                b_list = await client.get("/conversations", cookies=b_cookies)
                assert b_list.status_code == 200
                assert not any(
                    c["id"] == conv_id for c in b_list.json()["conversations"]
                )

                assert (
                    await client.get(
                        f"/conversations/{conv_id}", cookies=b_cookies
                    )
                ).status_code == 404
                assert (
                    await client.delete(
                        f"/conversations/{conv_id}", cookies=b_cookies
                    )
                ).status_code == 404
                assert (
                    await client.post(
                        "/chat",
                        json={"conversation_id": conv_id, "message": "Hijack"},
                        cookies=b_cookies,
                    )
                ).status_code == 404
                assert (
                    await client.post(
                        "/chat/resume",
                        json={"conversation_id": conv_id, "decision": "approve"},
                        cookies=b_cookies,
                    )
                ).status_code == 404

                # Invalid ObjectId returns 404 rather than 500
                assert (
                    await client.get(
                        "/conversations/not-an-object-id",
                        cookies=test_users["a"]["cookies"],
                    )
                ).status_code == 404

    @pytest.mark.asyncio
    async def test_delete_conversation_cleans_messages_runs_and_checkpoints(
        self, test_users
    ):
        service = _mock_gmail_service()
        llm = FakeLLM(
            [
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "call_del_1",
                            "name": "search_emails",
                            "args": {"query": "is:unread"},
                            "type": "tool_call",
                        }
                    ],
                ),
                AIMessage(content="Done searching."),
            ]
        )

        with (
            patch(
                "app.routes.chat.get_credentials",
                new=AsyncMock(return_value=MagicMock()),
            ),
            patch("app.routes.chat.get_llm", return_value=llm),
            patch("app.gmail.tools.gmail_service", return_value=service),
        ):
            async with AsyncClient(
                transport=ASGITransport(app=app),
                base_url="http://testserver",
            ) as client:
                resp = await client.post(
                    "/chat",
                    json={"message": "Search unread"},
                    cookies=test_users["a"]["cookies"],
                )
                conv_id = _parse_sse(resp.text)[0][1]["id"]
                conv_oid = ObjectId(conv_id)

                sync_db = get_sync_db()
                assert sync_db["conversations"].count_documents({"_id": conv_oid}) == 1
                assert sync_db["messages"].count_documents({"conversation_id": conv_oid}) == 2
                assert sync_db["agent_runs"].count_documents({"conversation_id": conv_oid}) == 1
                assert (
                    sync_db["langgraph_checkpoints"].count_documents(
                        {"thread_id": conv_id}
                    )
                    > 0
                )
                assert (
                    sync_db["langgraph_checkpoint_writes"].count_documents(
                        {"thread_id": conv_id}
                    )
                    > 0
                )

                del_resp = await client.delete(
                    f"/conversations/{conv_id}",
                    cookies=test_users["a"]["cookies"],
                )
                assert del_resp.status_code == 200
                assert del_resp.json() == {"ok": True}

                assert sync_db["conversations"].count_documents({"_id": conv_oid}) == 0
                assert sync_db["messages"].count_documents({"conversation_id": conv_oid}) == 0
                assert sync_db["agent_runs"].count_documents({"conversation_id": conv_oid}) == 0
                assert (
                    sync_db["langgraph_checkpoints"].count_documents(
                        {"thread_id": conv_id}
                    )
                    == 0
                )
                assert (
                    sync_db["langgraph_checkpoint_writes"].count_documents(
                        {"thread_id": conv_id}
                    )
                    == 0
                )
                assert (
                    await client.get(
                        f"/conversations/{conv_id}",
                        cookies=test_users["a"]["cookies"],
                    )
                ).status_code == 404

    @pytest.mark.asyncio
    async def test_rate_limit_returns_429_before_streaming(self, test_users):
        missing_oid = str(ObjectId())
        cookies = test_users["a"]["cookies"]

        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            for _ in range(20):
                r = await client.post(
                    "/chat",
                    json={"conversation_id": missing_oid, "message": "hi"},
                    cookies=cookies,
                )
                assert r.status_code == 404

            limited_chat = await client.post(
                "/chat",
                json={"conversation_id": missing_oid, "message": "hi"},
                cookies=cookies,
            )
            assert limited_chat.status_code == 429

            limited_resume = await client.post(
                "/chat/resume",
                json={"conversation_id": missing_oid, "decision": "approve"},
                cookies=cookies,
            )
            assert limited_resume.status_code == 429

    @pytest.mark.asyncio
    async def test_blank_message_rejected_and_stream_errors_sanitized(
        self, test_users
    ):
        service = _mock_gmail_service()
        llm = FakeLLM([RuntimeError("secret internal stack trace token-xyz")])

        with (
            patch(
                "app.routes.chat.get_credentials",
                new=AsyncMock(return_value=MagicMock()),
            ),
            patch("app.routes.chat.get_llm", return_value=llm),
            patch("app.gmail.tools.gmail_service", return_value=service),
        ):
            async with AsyncClient(
                transport=ASGITransport(app=app),
                base_url="http://testserver",
            ) as client:
                blank = await client.post(
                    "/chat",
                    json={"message": "   \n  "},
                    cookies=test_users["a"]["cookies"],
                )
                assert blank.status_code == 422

                err_resp = await client.post(
                    "/chat",
                    json={"message": "Trigger error"},
                    cookies=test_users["a"]["cookies"],
                )
                assert err_resp.status_code == 200
                events = _parse_sse(err_resp.text)
                assert [name for name, _ in events] == [
                    "conversation",
                    "error",
                    "done",
                ]
                assert "secret internal" not in err_resp.text
                assert (
                    events[1][1]["message"]
                    == "Something went wrong while processing your request."
                )

                conv_oid = ObjectId(events[0][1]["id"])
                run_doc = get_sync_db()["agent_runs"].find_one(
                    {"conversation_id": conv_oid}
                )
                assert run_doc is not None
                assert run_doc["status"] == "error"
