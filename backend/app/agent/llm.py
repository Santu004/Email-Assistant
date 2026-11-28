"""
Groq LLM factory for the Email AI Agent.
"""

from langchain_groq import ChatGroq

from app.core.config import settings


def get_llm() -> ChatGroq:
    """Return a deterministic ChatGroq client configured for tool calling."""
    return ChatGroq(
        model=settings.GROQ_MODEL,
        api_key=settings.GROQ_API_KEY,
        temperature=0,
        max_retries=3,
    )
