#!/usr/bin/env python3
"""
Step 1 Smoke Test
=================
1. Load .env
2. Verify langgraph-checkpoint-mongodb imports cleanly
3. Make one real Groq call with a bound dummy tool and assert the
   model returns a valid structured tool call.

Run from the backend/ directory:
    python scripts/smoke_test.py
"""

import os
import sys

# ── 1. Load .env ──────────────────────────────────────────────────

from dotenv import load_dotenv

load_dotenv()  # loads backend/.env by default

groq_key = os.getenv("GROQ_API_KEY", "")
groq_model = os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile")

if not groq_key:
    print("❌ GROQ_API_KEY is not set in .env")
    sys.exit(1)

print(f"✅ .env loaded  (GROQ_MODEL={groq_model})")

# ── 2. Verify langgraph-checkpoint-mongodb imports ────────────────

try:
    from langgraph.checkpoint.mongodb import MongoDBSaver  # noqa: F401
    print("✅ langgraph-checkpoint-mongodb imports cleanly")
except ImportError as exc:
    print(f"❌ Failed to import langgraph-checkpoint-mongodb: {exc}")
    sys.exit(1)

# ── 3. Groq tool-call smoke test ─────────────────────────────────

from langchain_core.tools import tool
from langchain_groq import ChatGroq


@tool
def get_weather(city: str) -> str:
    """Return the current weather for a city."""
    return f"Sunny, 22°C in {city}"


llm = ChatGroq(model=groq_model, api_key=groq_key, temperature=0)
llm_with_tools = llm.bind_tools([get_weather])

print(f"🔄 Calling Groq ({groq_model}) with bound tool…")
response = llm_with_tools.invoke("What is the weather in Paris?")

tool_calls = response.tool_calls
assert tool_calls, "Model did not return any tool calls"
tc = tool_calls[0]
assert tc["name"] == "get_weather", f"Unexpected tool name: {tc['name']}"
assert "city" in tc["args"], f"Missing 'city' arg: {tc['args']}"

print(f"✅ Groq returned valid tool call: {tc['name']}({tc['args']})")
print("\n🎉 All smoke tests passed!")
