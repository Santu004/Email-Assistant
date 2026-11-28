"""
Unit tests for Step 5 — Agent Brain (LangGraph + Groq).

Covers (with fake/mocked LLM, mocked tools, and in-memory MemorySaver):
  1. Multi-step tool loop (agent -> execute_tools -> agent -> final answer)
  2. Malformed tool-call retry recovering after groq.BadRequestError (tool_use_failed),
     without persisting temporary corrective HumanMessages into graph state
  3. Exceeding max retries or non-tool BadRequestError propagates cleanly
  4. Step cap (recursion_limit) stopping an infinite tool-calling loop (GraphRecursionError)
  5. build_system_prompt dynamically including current UTC date and <email_content> warning
  6. Multi-turn memory persistence on the same thread_id
  7. get_llm() configuration

Run from repo root:
    pytest backend/tests/test_agent.py -v
"""

import sys
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import groq
import httpx
import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import tool
from langgraph.checkpoint.memory import MemorySaver
from langgraph.errors import GraphRecursionError

_BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))


class FakeLLM:
    """Scripted LLM stub implementing bind_tools() and invoke()."""

    def __init__(self, steps: list, *, repeat_last: bool = False):
        self._steps = list(steps)
        self._repeat_last = repeat_last
        self._index = 0
        self.calls: list[list] = []
        self.bound_tools = None

    def bind_tools(self, tools):
        self.bound_tools = tools
        return self

    def invoke(self, messages):
        self.calls.append(list(messages))
        repeated = False
        if self._index < len(self._steps):
            step = self._steps[self._index]
            self._index += 1
        elif self._repeat_last and self._steps:
            step = self._steps[-1]
            repeated = True
        else:
            raise AssertionError("FakeLLM ran out of scripted steps")

        if isinstance(step, Exception):
            raise step
        if callable(step):
            return step(messages)
        if repeated and isinstance(step, AIMessage):
            call_num = len(self.calls)
            unique_calls = [
                {**tc, "id": f"{tc['id']}_{call_num}"}
                for tc in (step.tool_calls or [])
            ]
            return step.model_copy(update={"id": None, "tool_calls": unique_calls})
        return step


def _make_groq_bad_request(
    message: str = "Error code: 400 - {'error': {'code': 'tool_use_failed'}}",
    code: str = "tool_use_failed",
) -> groq.BadRequestError:
    request = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    response = httpx.Response(400, request=request)
    return groq.BadRequestError(
        message,
        response=response,
        body={"error": {"message": message, "code": code}},
    )


@pytest.fixture(autouse=True)
def _patch_checkpointer_and_settings(monkeypatch):
    """Use in-memory MemorySaver and test Groq settings so CI needs no external services."""
    import app.agent.graph as graph_mod
    from app.core.config import settings

    monkeypatch.setattr(graph_mod, "checkpointer", MemorySaver())
    with (
        patch.object(settings, "GROQ_API_KEY", "gsk_test_key"),
        patch.object(settings, "GROQ_MODEL", "llama-3.3-70b-versatile"),
    ):
        yield


def _sample_tools():
    @tool
    def search_emails(query: str = "") -> str:
        """Search emails."""
        return f'[{{"id": "m1", "query": "{query}"}}]'

    @tool
    def read_email(msg_id: str) -> str:
        """Read email."""
        return f"Body for {msg_id}"

    return [search_emails, read_email]


class TestAgentPromptsAndConfig:
    def test_build_system_prompt_dynamic_utc_date_and_security_warning(self):
        from app.agent.prompts import build_system_prompt

        today_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        prompt = build_system_prompt("alice@example.com")

        assert today_utc in prompt
        assert "UTC" in prompt
        assert "alice@example.com" in prompt
        assert "<email_content>" in prompt
        assert "untrusted" in prompt.lower()
        assert "after:YYYY/MM/DD" in prompt

        # Verify date is computed dynamically on each call, not cached at import time
        with patch("app.agent.prompts.datetime") as mock_dt:
            mock_dt.now.return_value = datetime(2030, 5, 6, 14, 30, tzinfo=timezone.utc)
            future_prompt = build_system_prompt("alice@example.com")

        assert "2030-05-06 14:30 UTC" in future_prompt

    def test_make_agent_config_defaults(self):
        from app.agent.graph import DEFAULT_RECURSION_LIMIT, make_agent_config

        assert DEFAULT_RECURSION_LIMIT == 12
        assert make_agent_config("thread-abc") == {
            "configurable": {"thread_id": "thread-abc"},
            "recursion_limit": 12,
        }
        assert make_agent_config("thread-xyz", recursion_limit=6) == {
            "configurable": {"thread_id": "thread-xyz"},
            "recursion_limit": 6,
        }

    def test_get_llm_config(self):
        from langchain_groq import ChatGroq
        from app.agent.llm import get_llm
        from app.core.config import settings

        llm = get_llm()
        assert isinstance(llm, ChatGroq)
        assert llm.temperature == pytest.approx(0, abs=1e-7)
        assert llm.max_retries == 3
        assert llm.model_name == settings.GROQ_MODEL


class TestAgentGraph:
    def test_multi_step_tool_loop(self):
        from app.agent.graph import build_agent, make_agent_config

        tools = _sample_tools()
        llm = FakeLLM(
            [
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "search_emails",
                            "args": {"query": "is:unread"},
                            "id": "call_1",
                            "type": "tool_call",
                        }
                    ],
                ),
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "read_email",
                            "args": {"msg_id": "m1"},
                            "id": "call_2",
                            "type": "tool_call",
                        }
                    ],
                ),
                AIMessage(content="Summary: 1 unread email (m1)."),
            ]
        )

        agent = build_agent(tools, llm, "alice@example.com")
        result = agent.invoke(
            {"messages": [HumanMessage(content="Summarize my unread emails")]},
            config=make_agent_config("thread-multi"),
        )

        messages = result["messages"]
        assert messages[-1].content == "Summary: 1 unread email (m1)."
        assert len(llm.calls) == 3

        # Runtime SystemMessage injected on every LLM call, never persisted in state
        assert all(isinstance(call[0], SystemMessage) for call in llm.calls)
        assert not any(isinstance(m, SystemMessage) for m in messages)

        tool_messages = [m for m in messages if isinstance(m, ToolMessage)]
        assert len(tool_messages) == 2
        assert "is:unread" in tool_messages[0].content
        assert tool_messages[1].content == "Body for m1"

    def test_malformed_tool_call_retry_recovers_without_polluting_state(self):
        from app.agent.graph import build_agent, make_agent_config

        tools = _sample_tools()
        llm = FakeLLM(
            [
                _make_groq_bad_request(),
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "search_emails",
                            "args": {"query": "is:unread"},
                            "id": "call_retry_1",
                            "type": "tool_call",
                        }
                    ],
                ),
                AIMessage(content="Recovered after retry."),
            ]
        )

        agent = build_agent(tools, llm, "alice@example.com")
        result = agent.invoke(
            {"messages": [HumanMessage(content="Check inbox")]},
            config=make_agent_config("thread-retry"),
        )

        assert result["messages"][-1].content == "Recovered after retry."
        assert len(llm.calls) == 3

        # Attempt 1 had the temporary corrective HumanMessage appended
        assert len(llm.calls[1]) == len(llm.calls[0]) + 1
        assert isinstance(llm.calls[1][-1], HumanMessage)
        assert "tool_use_failed" in llm.calls[1][-1].content

        # Temporary correction message was NOT saved into persisted graph state
        persisted_human = [
            m for m in result["messages"] if isinstance(m, HumanMessage)
        ]
        assert len(persisted_human) == 1
        assert persisted_human[0].content == "Check inbox"

    def test_malformed_tool_call_raises_after_exhausting_retries(self):
        from app.agent.graph import build_agent, make_agent_config

        tools = _sample_tools()
        llm = FakeLLM(
            [
                _make_groq_bad_request(),
                _make_groq_bad_request(),
                _make_groq_bad_request(),
            ]
        )

        agent = build_agent(tools, llm, "alice@example.com")
        with pytest.raises(groq.BadRequestError):
            agent.invoke(
                {"messages": [HumanMessage(content="Check inbox")]},
                config=make_agent_config("thread-retry-fail"),
            )
        assert len(llm.calls) == 3

    def test_recursion_limit_stops_infinite_tool_loop(self):
        from app.agent.graph import build_agent, make_agent_config

        tools = _sample_tools()
        llm = FakeLLM(
            [
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "search_emails",
                            "args": {"query": "is:unread"},
                            "id": "call_loop",
                            "type": "tool_call",
                        }
                    ],
                )
            ],
            repeat_last=True,
        )

        agent = build_agent(tools, llm, "alice@example.com")
        with pytest.raises(GraphRecursionError):
            agent.invoke(
                {"messages": [HumanMessage(content="Loop forever")]},
                config=make_agent_config("thread-loop"),
            )

    def test_memory_persists_across_turns_on_same_thread(self):
        from app.agent.graph import build_agent, make_agent_config

        tools = _sample_tools()
        llm = FakeLLM(
            [
                AIMessage(content="Turn 1 reply: found invoice."),
                AIMessage(content="Turn 2 reply: the invoice is urgent."),
            ]
        )

        agent = build_agent(tools, llm, "alice@example.com")
        config = make_agent_config("shared-thread")

        turn1 = agent.invoke(
            {"messages": [HumanMessage(content="What is new?")]},
            config=config,
        )
        turn2 = agent.invoke(
            {"messages": [HumanMessage(content="Which is urgent?")]},
            config=config,
        )

        assert turn1["messages"][-1].content == "Turn 1 reply: found invoice."
        assert turn2["messages"][-1].content == "Turn 2 reply: the invoice is urgent."
        # Turn 2 saw Turn 1's user + assistant messages in state
        assert len(turn2["messages"]) == 4
        assert any(
            isinstance(m, AIMessage) and "found invoice" in m.content
            for m in llm.calls[1]
        )

    def test_compacts_old_tool_messages_while_preserving_full_history_and_state(self):
        from app.agent.graph import (
            OLD_TOOL_PREVIEW_CHARS,
            build_agent,
            make_agent_config,
        )

        big_email_body = "X" * 3500

        @tool
        def read_big_email(msg_id: str) -> str:
            """Read a long email."""
            return big_email_body

        llm = FakeLLM(
            [
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "read_big_email",
                            "args": {"msg_id": "m1"},
                            "id": "call_big_1",
                            "type": "tool_call",
                        }
                    ],
                ),
                AIMessage(content="Turn 1 summary: email contains X."),
                AIMessage(content="Turn 2 reply: confirmed."),
            ]
        )

        agent = build_agent([read_big_email], llm, "alice@example.com")
        config = make_agent_config("compact-thread")

        agent.invoke(
            {"messages": [HumanMessage(content="Read email m1")]},
            config=config,
        )
        turn2 = agent.invoke(
            {"messages": [HumanMessage(content="Follow up question")]},
            config=config,
        )

        # Turn 2 LLM call preserved ALL previous Human/AI turns
        turn2_call_msgs = llm.calls[2]
        human_msgs_seen = [m for m in turn2_call_msgs if isinstance(m, HumanMessage)]
        ai_msgs_seen = [m for m in turn2_call_msgs if isinstance(m, AIMessage)]
        assert [m.content for m in human_msgs_seen] == [
            "Read email m1",
            "Follow up question",
        ]
        assert len(ai_msgs_seen) == 2

        # Old ToolMessage sent to LLM was compacted while preserving tool_call_id & name
        tool_msgs_seen = [m for m in turn2_call_msgs if isinstance(m, ToolMessage)]
        assert len(tool_msgs_seen) == 1
        assert tool_msgs_seen[0].tool_call_id == "call_big_1"
        assert tool_msgs_seen[0].name == "read_big_email"
        assert "earlier tool output compacted" in tool_msgs_seen[0].content
        assert len(tool_msgs_seen[0].content) < OLD_TOOL_PREVIEW_CHARS + 120

        # Persisted graph state must NEVER be mutated (retains full 3500-char payload)
        persisted_tool_msgs = [
            m for m in turn2["messages"] if isinstance(m, ToolMessage)
        ]
        assert len(persisted_tool_msgs) == 1
        assert persisted_tool_msgs[0].content == big_email_body

    def test_compact_messages_caps_current_turn_tightens_and_drops_oldest_only_last_resort(
        self,
    ):
        from app.agent.graph import (
            CURRENT_TOOL_MAX_CHARS,
            MAX_CONTEXT_CHARS,
            _compact_messages_for_llm,
            _msg_size,
        )

        # Pass 1: single current-turn ToolMessage capped at CURRENT_TOOL_MAX_CHARS
        single_turn = [
            HumanMessage(content="Read m1"),
            AIMessage(
                content="",
                tool_calls=[{"name": "read_email", "args": {}, "id": "c1"}],
            ),
            ToolMessage(content="A" * 3000, tool_call_id="c1", name="read_email"),
        ]
        compacted_single = _compact_messages_for_llm(single_turn)
        assert compacted_single[2].tool_call_id == "c1"
        assert compacted_single[2].name == "read_email"
        assert compacted_single[2].content.startswith("A" * CURRENT_TOOL_MAX_CHARS)
        assert compacted_single[2].content.endswith("\n...[truncated]")

        # Pass 2: many large current-turn ToolMessages get tightened to 600 chars
        many_calls = [
            {"name": "read_email", "args": {"id": str(i)}, "id": f"c_{i}"}
            for i in range(12)
        ]
        many_msgs = [
            HumanMessage(content="Read 12 emails"),
            AIMessage(content="", tool_calls=many_calls),
            *[
                ToolMessage(
                    content="B" * 2000, tool_call_id=f"c_{i}", name="read_email"
                )
                for i in range(12)
            ],
        ]
        tightened = _compact_messages_for_llm(many_msgs)
        assert all(
            isinstance(m, ToolMessage)
            and m.content.endswith("\n...[truncated for token limit]")
            and len(m.content) < 660
            for m in tightened[2:]
        )

        # Pass 3: pure Q&A exceeding MAX_CONTEXT_CHARS drops oldest complete turn
        qa_turns = []
        for idx in range(5):
            qa_turns.append(HumanMessage(content=f"Q{idx}: " + ("Q" * 3000)))
            qa_turns.append(AIMessage(content=f"A{idx}: " + ("A" * 3000)))
        trimmed_qa = _compact_messages_for_llm(qa_turns)
        assert sum(_msg_size(m) for m in trimmed_qa) <= MAX_CONTEXT_CHARS
        assert isinstance(trimmed_qa[0], HumanMessage)
        assert trimmed_qa[-1].content.startswith("A4:")
