"""
Unit and persistence tests for Step 6 — Human-in-the-Loop Approval Flow & Audit Log.

Covers:
  1. Approve flow: pauses at human_approval, inspects pending payload, resumes
     to execute send_email exactly once, and writes an executed audit_log record
  2. Reject & unclear decisions (e.g. "maybe", "yes", ""): executes zero risky
     tools, injects matching ToolMessages, and keeps subsequent turns healthy
  3. Edit flow: validates edited args against Pydantic schema (ValueError on
     invalid args), executes once with edited args, logs edited payload
  4. archive_email approval pause + INBOX removal + audit_log recording
  5. Real MongoDBSaver restart persistence across separate build_agent instances

Run from backend/:
    pytest tests/test_approval.py -v
"""

import base64
import copy
import email.policy
import sys
import uuid
from email.parser import BytesParser
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from dotenv import load_dotenv
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.memory import MemorySaver

_BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

load_dotenv(_BACKEND_DIR / ".env")

from app.agent.graph import (
    RISKY_TOOLS,
    apply_approval_decision,
    build_agent,
    get_pending_action,
    make_agent_config,
)
from app.db.mongo import get_sync_db
from app.gmail.tools import make_tools


class FakeLLM:
    """Scripted LLM stub implementing bind_tools() and invoke()."""

    def __init__(self, steps: list):
        self._steps = list(steps)
        self._index = 0
        self.calls: list[list] = []

    def bind_tools(self, tools):
        return self

    def invoke(self, messages):
        self.calls.append(list(messages))
        if self._index >= len(self._steps):
            raise AssertionError("FakeLLM ran out of scripted steps")
        step = self._steps[self._index]
        self._index += 1
        return step


class FakeAuditCollection:
    """In-memory stand-in for sync `audit_log` collection."""

    def __init__(self):
        self.docs: list[dict] = []

    def insert_one(self, doc: dict):
        self.docs.append(copy.deepcopy(doc))
        return MagicMock()


class FakeSyncDB:
    def __init__(self, audit_col: FakeAuditCollection):
        self._collections = {"audit_log": audit_col}

    def __getitem__(self, name: str):
        return self._collections[name]


@pytest.fixture()
def fake_audit_db(monkeypatch):
    import app.db.audit as audit_mod

    audit_col = FakeAuditCollection()
    fake_db = FakeSyncDB(audit_col)
    monkeypatch.setattr(audit_mod, "get_sync_db", lambda: fake_db)
    return audit_col


def _mock_gmail_service():
    service = MagicMock()
    messages_api = service.users.return_value.messages.return_value
    messages_api.send.return_value.execute.return_value = {
        "id": "sent-1",
        "threadId": "thr-1",
        "labelIds": ["SENT"],
    }
    messages_api.modify.return_value.execute.return_value = {
        "id": "msg-42",
        "labelIds": [],
    }
    return service


def _decode_raw_mime(raw_str: str):
    raw_bytes = base64.urlsafe_b64decode(raw_str.encode("ascii"))
    return BytesParser(policy=email.policy.default).parsebytes(raw_bytes)


class TestApprovalFlow:
    def test_approve_executes_send_once_and_logs_audit(self, fake_audit_db):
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
                                "subject": "Q4 Plan",
                                "body": "Please review attached summary.",
                            },
                            "type": "tool_call",
                        }
                    ],
                ),
                AIMessage(content="Your email to bob@example.com has been sent."),
            ]
        )

        with patch("app.gmail.tools.gmail_service", return_value=service):
            tools = make_tools(MagicMock())
            agent = build_agent(
                tools,
                llm,
                "sayan@example.com",
                user_id="user-1",
                checkpointer=MemorySaver(),
            )
            config = make_agent_config("approve-thread")

            # Step 1: pause before human_approval
            agent.invoke(
                {"messages": [HumanMessage(content="Send Q4 plan to Bob")]},
                config=config,
            )
            assert send_api.call_count == 0
            assert fake_audit_db.docs == []

            pending = get_pending_action(agent, config)
            assert pending is not None
            assert pending["tool_calls"] == [
                {
                    "id": "call_send_1",
                    "name": "send_email",
                    "args": {
                        "to": "bob@example.com",
                        "subject": "Q4 Plan",
                        "body": "Please review attached summary.",
                    },
                }
            ]

            # Step 2: approve & resume
            decision = apply_approval_decision(agent, config, tools, "approve")
            assert decision == "approve"
            resumed = agent.invoke(None, config=config)

        assert send_api.call_count == 1
        assert get_pending_action(agent, config) is None
        assert (
            resumed["messages"][-1].content
            == "Your email to bob@example.com has been sent."
        )

        assert len(fake_audit_db.docs) == 1
        audit_entry = fake_audit_db.docs[0]
        assert audit_entry["user_id"] == "user-1"
        assert audit_entry["action"] == "send_email"
        assert audit_entry["status"] == "executed"
        assert audit_entry["payload"] == {
            "tool_name": "send_email",
            "args": {
                "to": "bob@example.com",
                "subject": "Q4 Plan",
                "body": "Please review attached summary.",
            },
        }
        assert audit_entry["created_at"].tzinfo is None

    @pytest.mark.parametrize("decision", ["reject", "maybe", "yes", ""])
    def test_reject_and_unclear_decisions_execute_nothing_and_stay_valid(
        self, fake_audit_db, decision
    ):
        service = _mock_gmail_service()
        send_api = service.users.return_value.messages.return_value.send

        llm = FakeLLM(
            [
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "call_send_reject",
                            "name": "send_email",
                            "args": {
                                "to": "bob@example.com",
                                "subject": "Sensitive",
                                "body": "Do not send unless approved.",
                            },
                            "type": "tool_call",
                        }
                    ],
                ),
                AIMessage(content="Understood — I cancelled sending that email."),
                AIMessage(content="Here are your next options."),
            ]
        )

        with patch("app.gmail.tools.gmail_service", return_value=service):
            tools = make_tools(MagicMock())
            agent = build_agent(
                tools,
                llm,
                "sayan@example.com",
                user_id="user-2",
                checkpointer=MemorySaver(),
            )
            config = make_agent_config(f"reject-thread-{decision}")

            agent.invoke(
                {"messages": [HumanMessage(content="Send sensitive email")]},
                config=config,
            )
            assert send_api.call_count == 0

            normalized = apply_approval_decision(agent, config, tools, decision)
            assert normalized == "reject"

            resumed = agent.invoke(None, config=config)
            assert send_api.call_count == 0
            assert fake_audit_db.docs == []
            assert (
                resumed["messages"][-1].content
                == "Understood — I cancelled sending that email."
            )

            rejected_tool_msgs = [
                m for m in resumed["messages"] if isinstance(m, ToolMessage)
            ]
            assert len(rejected_tool_msgs) == 1
            assert rejected_tool_msgs[0].tool_call_id == "call_send_reject"
            assert "User rejected this action" in rejected_tool_msgs[0].content

            # Subsequent turn on the same thread must work cleanly
            next_turn = agent.invoke(
                {"messages": [HumanMessage(content="What else?")]},
                config=config,
            )
            assert next_turn["messages"][-1].content == "Here are your next options."

    def test_edit_validates_schema_and_sends_edited_payload(self, fake_audit_db):
        service = _mock_gmail_service()
        send_api = service.users.return_value.messages.return_value.send

        llm = FakeLLM(
            [
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "call_edit_1",
                            "name": "send_email",
                            "args": {
                                "to": "bob@example.com",
                                "subject": "Original Subject",
                                "body": "Original Body",
                            },
                            "type": "tool_call",
                        }
                    ],
                ),
                AIMessage(content="Sent your edited email!"),
            ]
        )

        with patch("app.gmail.tools.gmail_service", return_value=service):
            tools = make_tools(MagicMock())
            agent = build_agent(
                tools,
                llm,
                "sayan@example.com",
                user_id="user-3",
                checkpointer=MemorySaver(),
            )
            config = make_agent_config("edit-thread")

            agent.invoke(
                {"messages": [HumanMessage(content="Email Bob")]},
                config=config,
            )

            # Invalid edited args must raise ValueError
            with pytest.raises(ValueError):
                apply_approval_decision(
                    agent, config, tools, "edit", edited_args={"subject": "Missing to"}
                )
            with pytest.raises(ValueError):
                apply_approval_decision(
                    agent,
                    config,
                    tools,
                    "edit",
                    edited_args={
                        "to": "bob@example.com",
                        "subject": "S",
                        "body": "B",
                        "unexpected_field": "bad",
                    },
                )
            with pytest.raises(ValueError):
                apply_approval_decision(agent, config, tools, "edit", edited_args=None)

            edited = {
                "to": "bob@example.com",
                "subject": "Edited Subject",
                "body": "Edited Body",
            }
            decision = apply_approval_decision(
                agent, config, tools, "edit", edited_args=edited
            )
            assert decision == "edit"

            # Verify AIMessage was replaced in-place rather than duplicated
            state_before_resume = agent.get_state(config)
            ai_msgs = [
                m
                for m in state_before_resume.values["messages"]
                if isinstance(m, AIMessage)
            ]
            assert len(ai_msgs) == 1

            resumed = agent.invoke(None, config=config)

        assert send_api.call_count == 1
        raw_sent = send_api.call_args.kwargs["body"]["raw"]
        parsed = _decode_raw_mime(raw_sent)
        assert parsed["Subject"] == "Edited Subject"
        assert parsed.get_content().strip() == "Edited Body"
        assert "Original" not in parsed["Subject"]
        assert "Original" not in parsed.get_content()

        assert resumed["messages"][-1].content == "Sent your edited email!"
        assert len(fake_audit_db.docs) == 1
        assert fake_audit_db.docs[0]["payload"]["args"] == edited

    def test_archive_email_pauses_and_logs_audit_on_approve(self, fake_audit_db):
        assert RISKY_TOOLS == {"send_email", "archive_email"}
        service = _mock_gmail_service()
        modify_api = service.users.return_value.messages.return_value.modify

        llm = FakeLLM(
            [
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "call_arch_1",
                            "name": "archive_email",
                            "args": {"msg_id": "msg-42"},
                            "type": "tool_call",
                        }
                    ],
                ),
                AIMessage(content="Archived message msg-42."),
            ]
        )

        with patch("app.gmail.tools.gmail_service", return_value=service):
            tools = make_tools(MagicMock())
            agent = build_agent(
                tools,
                llm,
                "sayan@example.com",
                user_id="user-4",
                checkpointer=MemorySaver(),
            )
            config = make_agent_config("archive-thread")

            agent.invoke(
                {"messages": [HumanMessage(content="Archive msg-42")]},
                config=config,
            )
            assert modify_api.call_count == 0
            pending = get_pending_action(agent, config)
            assert pending["tool_calls"][0]["name"] == "archive_email"

            apply_approval_decision(agent, config, tools, "approve")
            resumed = agent.invoke(None, config=config)

        assert modify_api.call_count == 1
        modify_api.assert_called_once_with(
            userId="me", id="msg-42", body={"removeLabelIds": ["INBOX"]}
        )
        assert resumed["messages"][-1].content == "Archived message msg-42."
        assert len(fake_audit_db.docs) == 1
        assert fake_audit_db.docs[0]["action"] == "archive_email"
        assert fake_audit_db.docs[0]["payload"]["args"] == {"msg_id": "msg-42"}

    def test_apply_approval_decision_raises_when_not_paused(self, fake_audit_db):
        service = _mock_gmail_service()
        llm = FakeLLM([AIMessage(content="Hello!")])

        with patch("app.gmail.tools.gmail_service", return_value=service):
            tools = make_tools(MagicMock())
            agent = build_agent(
                tools,
                llm,
                "sayan@example.com",
                user_id="user-5",
                checkpointer=MemorySaver(),
            )
            config = make_agent_config("not-paused")
            agent.invoke(
                {"messages": [HumanMessage(content="Hi")]},
                config=config,
            )

            assert get_pending_action(agent, config) is None
            with pytest.raises(ValueError, match="No pending approval"):
                apply_approval_decision(agent, config, tools, "approve")

    def test_risky_tool_network_error_logs_audit_and_unblocks_thread(
        self, fake_audit_db
    ):
        service = _mock_gmail_service()
        send_api = service.users.return_value.messages.return_value.send
        send_api.return_value.execute.side_effect = OSError(
            "Unable to find the server at gmail.googleapis.com"
        )

        llm = FakeLLM(
            [
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "call_send_err",
                            "name": "send_email",
                            "args": {
                                "to": "bob@example.com",
                                "subject": "Status",
                                "body": "Checking in",
                            },
                            "type": "tool_call",
                        }
                    ],
                ),
                AIMessage(
                    content="I could not send the email due to a network error."
                ),
                AIMessage(content="Ready when you want to try again."),
            ]
        )

        with patch("app.gmail.tools.gmail_service", return_value=service):
            tools = make_tools(MagicMock())
            agent = build_agent(
                tools,
                llm,
                "sayan@example.com",
                user_id="user-err-1",
                checkpointer=MemorySaver(),
            )
            config = make_agent_config("send-error-thread")

            agent.invoke(
                {"messages": [HumanMessage(content="Send status to Bob")]},
                config=config,
            )
            apply_approval_decision(agent, config, tools, "approve")
            resumed = agent.invoke(None, config=config)

            assert (
                resumed["messages"][-1].content
                == "I could not send the email due to a network error."
            )
            assert agent.get_state(config).next == ()
            assert get_pending_action(agent, config) is None

            err_tool_msgs = [
                m for m in resumed["messages"] if isinstance(m, ToolMessage)
            ]
            assert len(err_tool_msgs) == 1
            assert err_tool_msgs[0].tool_call_id == "call_send_err"
            assert err_tool_msgs[0].status == "error"
            assert "OSError" in err_tool_msgs[0].content
            assert "Do NOT automatically retry" in err_tool_msgs[0].content

            assert len(fake_audit_db.docs) == 1
            assert fake_audit_db.docs[0]["action"] == "send_email"
            assert fake_audit_db.docs[0]["status"] == "error"

            # Subsequent turn on the same thread works cleanly (not stuck)
            follow_up = agent.invoke(
                {"messages": [HumanMessage(content="Ok, thanks")]},
                config=config,
            )
            assert (
                follow_up["messages"][-1].content
                == "Ready when you want to try again."
            )

    def test_safe_tool_network_error_does_not_get_stuck_at_execute_tools(
        self, fake_audit_db
    ):
        service = _mock_gmail_service()
        list_api = service.users.return_value.messages.return_value.list
        list_api.return_value.execute.side_effect = OSError("Temporary DNS failure")

        llm = FakeLLM(
            [
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "call_search_err",
                            "name": "search_emails",
                            "args": {"query": "is:unread"},
                            "type": "tool_call",
                        }
                    ],
                ),
                AIMessage(content="Gmail is temporarily unreachable."),
            ]
        )

        with patch("app.gmail.tools.gmail_service", return_value=service):
            tools = make_tools(MagicMock())
            agent = build_agent(
                tools,
                llm,
                "sayan@example.com",
                user_id="user-err-2",
                checkpointer=MemorySaver(),
            )
            config = make_agent_config("search-error-thread")

            result = agent.invoke(
                {"messages": [HumanMessage(content="Check unread mail")]},
                config=config,
            )

        assert result["messages"][-1].content == "Gmail is temporarily unreachable."
        assert agent.get_state(config).next == ()
        err_msgs = [m for m in result["messages"] if isinstance(m, ToolMessage)]
        assert len(err_msgs) == 1
        assert err_msgs[0].status == "error"
        assert "Temporary DNS failure" in err_msgs[0].content
        assert fake_audit_db.docs == []


class TestRestartPersistence:
    def test_pending_approval_survives_simulated_restart_with_mongodb_saver(self):
        thread_id = f"test-step6-restart-{uuid.uuid4().hex}"
        user_id = f"test-step6-user-{uuid.uuid4().hex}"
        config = make_agent_config(thread_id)
        sync_db = get_sync_db()

        service = _mock_gmail_service()
        send_api = service.users.return_value.messages.return_value.send

        try:
            with patch("app.gmail.tools.gmail_service", return_value=service):
                # Instance 1 before "restart"
                tools_1 = make_tools(MagicMock())
                llm_1 = FakeLLM(
                    [
                        AIMessage(
                            content="",
                            tool_calls=[
                                {
                                    "id": "call_restart_1",
                                    "name": "send_email",
                                    "args": {
                                        "to": "alice@example.com",
                                        "subject": "Persist Check",
                                        "body": "Survived server restart!",
                                    },
                                    "type": "tool_call",
                                }
                            ],
                        )
                    ]
                )
                agent_1 = build_agent(
                    tools_1, llm_1, "sayan@example.com", user_id=user_id
                )
                agent_1.invoke(
                    {"messages": [HumanMessage(content="Send persist check")]},
                    config=config,
                )
                assert send_api.call_count == 0

                # Instance 2 simulating fresh process after server restart
                tools_2 = make_tools(MagicMock())
                llm_2 = FakeLLM(
                    [AIMessage(content="Sent after restart successfully.")]
                )
                agent_2 = build_agent(
                    tools_2, llm_2, "sayan@example.com", user_id=user_id
                )

                pending = get_pending_action(agent_2, config)
                assert pending is not None
                assert pending["tool_calls"] == [
                    {
                        "id": "call_restart_1",
                        "name": "send_email",
                        "args": {
                            "to": "alice@example.com",
                            "subject": "Persist Check",
                            "body": "Survived server restart!",
                        },
                    }
                ]

                apply_approval_decision(agent_2, config, tools_2, "approve")
                resumed = agent_2.invoke(None, config=config)

            assert send_api.call_count == 1
            assert resumed["messages"][-1].content == "Sent after restart successfully."
            audit_doc = sync_db["audit_log"].find_one({"user_id": user_id})
            assert audit_doc is not None
            assert audit_doc["action"] == "send_email"
            assert audit_doc["status"] == "executed"
        finally:
            sync_db["langgraph_checkpoints"].delete_many({"thread_id": thread_id})
            sync_db["langgraph_checkpoint_writes"].delete_many(
                {"thread_id": thread_id}
            )
            sync_db["audit_log"].delete_many({"user_id": user_id})
