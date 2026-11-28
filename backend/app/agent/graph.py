"""
LangGraph agent graph, module-level MongoDB checkpointer, HITL approval gate, and helpers.
"""

from typing import Literal

import groq
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.checkpoint.mongodb import MongoDBSaver
from langgraph.graph import END, START, StateGraph
from langgraph.prebuilt import ToolNode
from pydantic import ValidationError

from app.agent.prompts import build_system_prompt
from app.agent.state import AgentState
from app.db.audit import log_audit_sync
from app.db.mongo import get_sync_client, get_sync_db

DEFAULT_RECURSION_LIMIT = 12
RISKY_TOOLS = {"send_email", "archive_email"}

MAX_CONTEXT_CHARS = 18000       # ~4,500 tokens, leaving headroom under Groq's 8,000 TPM cap for system prompt + tool schemas + reply
OLD_TOOL_PREVIEW_CHARS = 200    # compact raw email payloads from earlier turns (AI already summarized them)
CURRENT_TOOL_MAX_CHARS = 2000   # cap individual tool outputs in the active turn

_MAX_TOOL_CALL_RETRIES = 2
_REJECTION_MESSAGE = "User rejected this action. Do not retry unless asked again."

_TOOL_RETRY_PROMPT = (
    "Your previous tool call failed validation (`tool_use_failed`). "
    "Retry using the exact registered tool name and valid JSON arguments "
    "matching the tool schema, or reply directly without calling a tool."
)

# Shared module-level MongoDB checkpointer (reused across all requests).
checkpointer = MongoDBSaver(
    get_sync_client(),
    db_name=get_sync_db().name,
    checkpoint_collection_name="langgraph_checkpoints",
    writes_collection_name="langgraph_checkpoint_writes",
)


def _msg_size(m) -> int:
    return len(str(m.content)) + len(str(getattr(m, "tool_calls", "") or ""))


def _compact_messages_for_llm(messages: list) -> list:
    """Preserve all Human/AI turns; shrink old raw ToolMessages so requests stay under Groq's 8K TPM cap."""
    last_human_idx = -1
    for i, m in enumerate(messages):
        if isinstance(m, HumanMessage):
            last_human_idx = i

    # Pass 1: compact old ToolMessages aggressively, keep current-turn ToolMessages readable
    compacted = []
    for i, m in enumerate(messages):
        if isinstance(m, ToolMessage):
            text = str(m.content)
            is_current_turn = i > last_human_idx
            limit = CURRENT_TOOL_MAX_CHARS if is_current_turn else OLD_TOOL_PREVIEW_CHARS
            if len(text) > limit:
                suffix = (
                    "\n...[truncated]"
                    if is_current_turn
                    else "\n...[earlier tool output compacted; re-call tool if full text needed]"
                )
                compacted.append(
                    ToolMessage(
                        content=text[:limit] + suffix,
                        tool_call_id=m.tool_call_id,
                        name=m.name,
                    )
                )
            else:
                compacted.append(m)
        else:
            compacted.append(m)

    # Pass 2: if current turn alone fetched many large emails, tighten current-turn ToolMessages first
    if sum(_msg_size(m) for m in compacted) > MAX_CONTEXT_CHARS:
        tightened = []
        for i, m in enumerate(compacted):
            if i > last_human_idx and isinstance(m, ToolMessage) and len(str(m.content)) > 600:
                tightened.append(
                    ToolMessage(
                        content=str(m.content)[:600] + "\n...[truncated for token limit]",
                        tool_call_id=m.tool_call_id,
                        name=m.name,
                    )
                )
            else:
                tightened.append(m)
        compacted = tightened

    # Pass 3 (last-resort safety valve only): drop oldest complete turn ONLY if pure Q&A text still exceeds budget
    while sum(_msg_size(m) for m in compacted) > MAX_CONTEXT_CHARS:
        human_indices = [i for i, m in enumerate(compacted) if isinstance(m, HumanMessage)]
        if len(human_indices) <= 1:
            break
        compacted = compacted[human_indices[1]:]

    return compacted


def make_agent_config(
    thread_id: str,
    recursion_limit: int = DEFAULT_RECURSION_LIMIT,
) -> dict:
    """Build the LangGraph runnable config for a conversation *thread_id*."""
    return {
        "configurable": {"thread_id": thread_id},
        "recursion_limit": recursion_limit,
    }


def _route_after_agent(
    state: AgentState,
) -> Literal["human_approval", "execute_tools", "__end__"]:
    """Route risky tool calls to `human_approval`, safe ones to `execute_tools`."""
    last_message = state["messages"][-1]
    tool_calls = getattr(last_message, "tool_calls", None) or []
    if not tool_calls:
        return END
    if any(tc.get("name") in RISKY_TOOLS for tc in tool_calls):
        return "human_approval"
    return "execute_tools"


def _handle_tool_error(exc: Exception) -> str:
    """Convert tool/network exceptions into a safe error ToolMessage for the LLM."""
    return (
        f"Tool execution failed ({type(exc).__name__}: {exc}). "
        "Report this failure clearly to the user. "
        "Do NOT automatically retry sending or archiving without asking the user first."
    )


def build_agent(
    tools,
    llm,
    user_email: str,
    user_id: str | None = None,
    checkpointer=None,
):
    """Compile the LangGraph agent with persistent checkpoints and approval gate."""
    active_checkpointer = (
        checkpointer if checkpointer is not None else globals()["checkpointer"]
    )
    llm_with_tools = llm.bind_tools(tools)
    tool_node = ToolNode(tools, handle_tool_errors=_handle_tool_error)

    def agent_node(state: AgentState) -> dict:
        # Inject fresh SystemMessage and compact old ToolMessages transiently
        # without mutating persisted graph state.
        compacted_messages = _compact_messages_for_llm(state["messages"])
        call_messages = [
            SystemMessage(content=build_system_prompt(user_email)),
            *compacted_messages,
        ]

        for attempt in range(_MAX_TOOL_CALL_RETRIES + 1):
            try:
                response = llm_with_tools.invoke(call_messages)
                return {"messages": [response]}
            except groq.BadRequestError as exc:
                is_tool_failure = (
                    "tool_use_failed" in str(exc)
                    or "tool_use_failed" in repr(getattr(exc, "body", ""))
                )
                if not is_tool_failure or attempt >= _MAX_TOOL_CALL_RETRIES:
                    raise
                # Append temporary correction only to this retry prompt, not state.
                call_messages = [
                    *call_messages,
                    HumanMessage(content=_TOOL_RETRY_PROMPT),
                ]

    def execute_tools_node(state: AgentState) -> dict:
        last_message = state["messages"][-1]
        tool_calls = getattr(last_message, "tool_calls", None) or []
        result = tool_node.invoke(state)
        result_messages = result.get("messages") or []

        msg_by_call_id = {
            getattr(m, "tool_call_id", None): m
            for m in result_messages
            if getattr(m, "tool_call_id", None)
        }
        for tc in tool_calls:
            tool_name = tc.get("name")
            if tool_name in RISKY_TOOLS:
                tool_msg = msg_by_call_id.get(tc.get("id"))
                audit_status = (
                    "error"
                    if getattr(tool_msg, "status", None) == "error"
                    else "executed"
                )
                log_audit_sync(
                    user_id=user_id,
                    action=tool_name,
                    payload={"tool_name": tool_name, "args": tc.get("args") or {}},
                    status=audit_status,
                )

        return result

    workflow = StateGraph(AgentState)
    workflow.add_node("agent", agent_node)
    workflow.add_node("human_approval", lambda state: state)
    workflow.add_node("execute_tools", execute_tools_node)

    workflow.add_edge(START, "agent")
    workflow.add_conditional_edges(
        "agent",
        _route_after_agent,
        {
            "human_approval": "human_approval",
            "execute_tools": "execute_tools",
            END: END,
        },
    )
    workflow.add_edge("human_approval", "execute_tools")
    workflow.add_edge("execute_tools", "agent")

    return workflow.compile(
        checkpointer=active_checkpointer,
        interrupt_before=["human_approval"],
    )


def get_pending_action(agent, config: dict) -> dict | None:
    """Return pending tool calls if paused at `human_approval`, else None."""
    state = agent.get_state(config)
    next_nodes = getattr(state, "next", None) or ()
    if "human_approval" not in next_nodes:
        return None

    messages = (getattr(state, "values", None) or {}).get("messages") or []
    if not messages:
        return None

    last_msg = messages[-1]
    tool_calls = getattr(last_msg, "tool_calls", None) or []
    if not tool_calls:
        return None

    return {
        "tool_calls": [
            {
                "id": tc.get("id"),
                "name": tc.get("name"),
                "args": dict(tc.get("args") or {}),
            }
            for tc in tool_calls
        ]
    }


def apply_approval_decision(
    agent,
    config: dict,
    tools,
    decision: str,
    edited_args: dict | None = None,
    tool_call_id: str | None = None,
) -> str:
    """Apply approve / edit / reject to a graph paused at `human_approval`."""
    state = agent.get_state(config)
    next_nodes = getattr(state, "next", None) or ()
    if "human_approval" not in next_nodes:
        raise ValueError("No pending approval")

    messages = (getattr(state, "values", None) or {}).get("messages") or []
    if not messages:
        raise ValueError("No pending approval")

    last_msg = messages[-1]
    tool_calls = getattr(last_msg, "tool_calls", None) or []
    if not tool_calls:
        raise ValueError("No pending approval")

    normalized = decision.strip().lower() if isinstance(decision, str) else ""
    if normalized not in {"approve", "edit"}:
        normalized = "reject"

    if normalized == "approve":
        return "approve"

    if normalized == "edit":
        if not isinstance(edited_args, dict):
            raise ValueError("edited_args must be a dictionary")

        target_tc = None
        for tc in tool_calls:
            if tool_call_id is not None:
                if tc.get("id") == tool_call_id and tc.get("name") in RISKY_TOOLS:
                    target_tc = tc
                    break
            elif tc.get("name") in RISKY_TOOLS:
                target_tc = tc
                break

        if target_tc is None:
            raise ValueError("Target risky tool call not found")

        tool_map = {t.name: t for t in tools}
        target_tool = tool_map.get(target_tc["name"])
        if target_tool is None or getattr(target_tool, "args_schema", None) is None:
            raise ValueError(f"Schema unavailable for tool '{target_tc['name']}'")

        schema = target_tool.args_schema
        extra_keys = set(edited_args.keys()) - set(schema.model_fields.keys())
        if extra_keys:
            raise ValueError(f"Unexpected arguments: {sorted(extra_keys)}")

        try:
            validated_args = schema.model_validate(edited_args).model_dump(
                exclude_none=True
            )
        except ValidationError as exc:
            raise ValueError(f"Invalid edited arguments: {exc}") from exc

        updated_tool_calls = [
            (
                {
                    "id": tc["id"],
                    "name": tc["name"],
                    "args": validated_args,
                    "type": tc.get("type", "tool_call"),
                }
                if tc.get("id") == target_tc.get("id")
                else tc
            )
            for tc in tool_calls
        ]

        updated_msg = AIMessage(
            content=last_msg.content,
            id=last_msg.id,
            tool_calls=updated_tool_calls,
            additional_kwargs=dict(getattr(last_msg, "additional_kwargs", {}) or {}),
            response_metadata=dict(getattr(last_msg, "response_metadata", {}) or {}),
        )
        agent.update_state(
            config,
            {"messages": [updated_msg]},
            as_node="human_approval",
        )
        return "edit"

    # Reject (or any unclear decision)
    rejected_msgs = [
        ToolMessage(
            content=_REJECTION_MESSAGE,
            tool_call_id=tc["id"],
            name=tc["name"],
        )
        for tc in tool_calls
    ]
    agent.update_state(
        config,
        {"messages": rejected_msgs},
        as_node="execute_tools",
    )
    return "reject"


def _build_readonly_graph(active_checkpointer):
    """Build a lightweight graph matching topology for checkpoint-only reads."""
    workflow = StateGraph(AgentState)
    workflow.add_node("agent", lambda state: state)
    workflow.add_node("human_approval", lambda state: state)
    workflow.add_node("execute_tools", lambda state: state)

    workflow.add_edge(START, "agent")
    workflow.add_conditional_edges(
        "agent",
        _route_after_agent,
        {
            "human_approval": "human_approval",
            "execute_tools": "execute_tools",
            END: END,
        },
    )
    workflow.add_edge("human_approval", "execute_tools")
    workflow.add_edge("execute_tools", "agent")

    return workflow.compile(
        checkpointer=active_checkpointer,
        interrupt_before=["human_approval"],
    )


_default_checkpointer_ref = checkpointer
_readonly_agent = _build_readonly_graph(checkpointer)


def get_pending_action_by_thread(
    thread_id: str,
    checkpointer=None,
) -> dict | None:
    """Inspect pending approval state for *thread_id* without LLM or OAuth creds."""
    active_checkpointer = (
        checkpointer if checkpointer is not None else globals()["checkpointer"]
    )
    if active_checkpointer is _default_checkpointer_ref:
        reader = _readonly_agent
    else:
        reader = _build_readonly_graph(active_checkpointer)
    return get_pending_action(reader, make_agent_config(thread_id))
