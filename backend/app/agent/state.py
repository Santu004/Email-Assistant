"""
LangGraph state definition for the Email AI Agent.
"""

from typing import Annotated, TypedDict

from langgraph.graph.message import add_messages


class AgentState(TypedDict):
    """Conversation state persisted across agent steps and turns."""

    messages: Annotated[list, add_messages]
