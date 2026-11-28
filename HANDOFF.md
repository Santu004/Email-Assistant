# HANDOFF — Steps 1–9 Complete

## Status

| Step | Status |
|------|--------|
| Step 1: Setup + Smoke Test | ✅ Done |
| Step 2: Backend Foundation | ✅ Done |
| Step 3: Google OAuth | ✅ Done |
| Step 4: Gmail Tools | ✅ Done |
| Step 5: Agent Brain | ✅ Done |
| Step 6: Approval Flow | ✅ Done |
| Step 7: Chat API | ✅ Done |
| Step 8: Frontend | ✅ Done |
| Step 9: Security & Testing Pass | ✅ Done |
| Step 10: Deploy | ⬜ Not started |

---

## File Map

```
Email-Agent-02/
├── .gitignore
├── docker-compose.yml              # mongo:7 + redis:7 with persistent volume
├── PROJECT_PLAN.md
├── HANDOFF.md                       # ← this file
│
└── backend/
    ├── .env                         # real secrets (git-ignored)
    ├── .env.example                 # template with every variable
    ├── requirements.txt             # pinned dependency ranges
    ├── Dockerfile
    │
    ├── scripts/
    │   ├── smoke_test.py            # Step 1: Groq tool-call + checkpoint import
    │   ├── test_gmail_live.py       # Step 4: Live Mongo user + search_emails test
    │   └── test_agent_e2e.py        # Step 5: Live 2-turn E2E agent + MongoDBSaver check
    │
    ├── tests/
    │   ├── __init__.py
    │   ├── test_foundation.py       # 11 unit tests (Fernet, JWT, rate limiter)
    │   ├── test_auth.py             # Step 3 unit tests (PKCE, state, scopes, refresh)
    │   ├── test_gmail_tools.py      # Step 4 unit tests (MIME, truncation, wrapping, archive)
    │   ├── test_agent.py            # Step 5 unit tests (loop, retry, recursion limit, prompt, compaction)
    │   ├── test_approval.py         # Step 6 tests (approve, reject, edit, archive, tool errors, restart)
    │   ├── test_chat_api.py         # Step 7 tests (SSE stream, CRUD, isolation, 409/400/429)
    │   └── test_security.py         # Step 9 tests (Origin/CORS, prompt injection, DELETE /auth/account)
    │
    └── app/
        ├── __init__.py
        ├── main.py                  # FastAPI app, lifespan, Origin middleware, CORS, /healthz, routers
        │
        ├── agent/
        │   ├── __init__.py
        │   ├── llm.py               # get_llm() ChatGroq factory (temperature=0, max_retries=3)
        │   ├── prompts.py           # build_system_prompt(user_email) with UTC time + bullet format + safety rule
        │   ├── state.py             # AgentState(TypedDict) with add_messages reducer
        │   └── graph.py             # Shared MongoDBSaver, RISKY_TOOLS gate, pending/resume helpers, readonly thread reader
        │
        ├── auth/
        │   ├── __init__.py
        │   ├── google_oauth.py      # PKCE Flow, userinfo, get_credentials + refresh
        │   ├── deps.py              # current_user FastAPI dependency (JWT cookie)
        │   └── routes.py            # /auth/login, /auth/callback, /auth/me, /auth/logout
        │
        ├── core/
        │   ├── __init__.py
        │   ├── config.py            # pydantic-settings Settings
        │   ├── security.py          # Fernet encrypt/decrypt + JWT cookie helpers
        │   └── rate_limit.py        # Redis fixed-window per-user rate limiter
        │
        ├── db/
        │   ├── __init__.py
        │   ├── mongo.py             # Async (Motor) + Sync (PyMongo) clients, indexes
        │   ├── users.py             # upsert_user, update_access_token, mark_needs_reauth, get_user_by_id
        │   ├── audit.py             # log_audit_sync() into sync_db.audit_log
        │   └── chats.py             # Conversation/message/agent_run CRUD + multi-collection delete
        │
        ├── gmail/
        │   ├── __init__.py
        │   ├── client.py            # Gmail v1 API wrappers, MIME parser/builder (MAX_BODY_CHARS=3000)
        │   └── tools.py             # wrap_untrusted + make_tools() (6 LangChain StructuredTools)
        │
        └── routes/
            ├── __init__.py
            ├── conversations.py     # GET /conversations, GET/DELETE /conversations/{id}
            └── chat.py              # POST /chat, POST /chat/resume SSE streaming endpoints

└── frontend/
    ├── .env.example                 # NEXT_PUBLIC_API_URL=http://localhost:8000
    ├── package.json                 # Next.js 16, React 19, Tailwind v4, react-markdown, lucide-react
    ├── lib/
    │   ├── types.ts                 # Locked REST + SSE TypeScript contracts
    │   └── api.ts                   # fetch(..., credentials: "include"), SSE stream parser, deleteAccount()
    ├── components/
    │   ├── ReconnectBanner.tsx      # Amber reconnect banner on needs_reauth / 401 reconnect_google
    │   ├── Sidebar.tsx              # User info, New Chat, conversation list + delete, Delete Account, Privacy link
    │   ├── ApprovalCard.tsx         # Full send/archive preview + Approve / Edit / Reject controls
    │   └── ChatPanel.tsx            # Safe react-markdown replies, tool indicators, input lock on pending
    └── app/
        ├── layout.tsx               # App metadata + fonts
        ├── page.tsx                 # Redirects / -> /dashboard
        ├── login/page.tsx           # Google OAuth sign-in + Suspense error banner handling
        ├── privacy/page.tsx         # Public Privacy Policy page (Google verification requirement)
        └── dashboard/page.tsx       # Auth guard, ?c= reload restoration, Delete Account, SSE chat + resume
```

---

## Frozen Package Versions

| Package | Version |
|---------|---------|
| fastapi | 0.165.0 |
| uvicorn[standard] | 0.54.0 |
| pydantic-settings | 2.16.3 |
| pymongo | 4.20.2 |
| motor | 3.7.1 |
| redis | 8.2.0 |
| cryptography | 50.0.2 |
| PyJWT | 2.15.1 |
| langchain-groq | 1.2.1 |
| langgraph | 1.2.24 |
| langgraph-checkpoint-mongodb | 0.5.1 |
| pytest | 9.2.0 |
| pytest-asyncio | 1.5.0 |
| httpx | 0.29.0 |

---

## MongoDB Collections & Indexes

| Collection | Indexes |
|------------|---------|
| `users` | `email` (unique) |
| `conversations` | `user_id` |
| `messages` | `conversation_id` |
| `agent_runs` | `conversation_id`, `user_id` |
| `audit_log` | `user_id`, `created_at` |
| `oauth_states` | `state` (unique), `created_at` (TTL 600s) |
| `langgraph_checkpoints` | Managed by LangGraph `MongoDBSaver` |
| `langgraph_checkpoint_writes` | Managed by LangGraph `MongoDBSaver` |

---

## Environment Variables (`.env`)

| Variable | Purpose |
|----------|---------|
| `APP_NAME` | Display name |
| `BACKEND_URL` | Used to derive `is_prod` / `cookie_secure` |
| `FRONTEND_URL` | CORS origin |
| `GOOGLE_CLIENT_ID` | Google OAuth client ID |
| `GOOGLE_CLIENT_SECRET` | Google OAuth client secret |
| `GROQ_API_KEY` | Groq LLM API key |
| `GROQ_MODEL` | Groq model name (default: `llama-3.3-70b-versatile`) |
| `MONGODB_URI` | MongoDB connection string (must include DB name) |
| `REDIS_URL` | Redis connection string |
| `TOKEN_ENCRYPTION_KEY` | Fernet key for encrypting Google tokens at rest |
| `JWT_SECRET` | Secret for signing session JWTs |
| `JWT_EXPIRY_HOURS` | Session lifetime in hours (default: 168 = 7 days) |

---

## Terminal Commands

```bash
# ── 1. Generate secrets ──
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
python -c "import secrets; print(secrets.token_urlsafe(64))"
# Put those values in backend/.env as TOKEN_ENCRYPTION_KEY and JWT_SECRET

# ── 2. Start Docker services ──
docker compose up -d

# ── 3. Install Python deps ──
cd backend
python -m venv .venv
.venv\Scripts\activate        # Windows  (source .venv/bin/activate on Linux/Mac)
pip install -r requirements.txt

# ── 4. Freeze working versions ──
pip freeze > requirements-lock.txt

# ── 5. Run smoke test (Step 1 "done when") ──
python scripts/smoke_test.py

# ── 6. Start FastAPI ──
uvicorn app.main:app --reload

# ── 7. Verify /healthz ──
curl http://localhost:8000/healthz
# → {"ok":true,"mongo":"ok","redis":"ok"}

# ── 8. Run unit tests (Step 2 "done when") ──
pytest tests/ -v
# → 11 passed
```

---

## Auth Endpoints (Step 3)

| Method & Path | Purpose |
|---------------|---------|
| `GET /auth/login` | Build Google OAuth PKCE flow (`access_type="offline"`, `prompt="consent"`), store `{state, code_verifier, created_at}` in `oauth_states`, redirect to Google |
| `GET /auth/callback` | Handle `error=access_denied`, atomically consume `state` via `find_one_and_delete` (400 on replay), exchange code with stored `code_verifier`, enforce `gmail.modify` scope, upsert encrypted tokens, set HttpOnly JWT cookie, redirect to `${FRONTEND_URL}/dashboard` |
| `GET /auth/me` | Protected by `current_user`; returns `{"email", "name", "needs_reauth"}` |
| `POST /auth/logout` | Clear HttpOnly session cookie and return `{"ok": true}` |

Token lifecycle helper `get_credentials(user)` in `app/auth/google_oauth.py` guards missing `encrypted_refresh_token`, auto-refreshes expired tokens and persists the updated encrypted access token, and catches `RefreshError` to mark `needs_reauth=True` and raise HTTP 401 (`reconnect_google`).

> **Note:** Ensure `google-auth`, `google-auth-oauthlib`, and `google-api-python-client` are installed in the backend `.venv` before running tests or starting the server.

---

## Gmail Tools (Step 4)

Implemented in `backend/app/gmail/client.py` and `backend/app/gmail/tools.py`:

- **MIME parsing & building (`client.py`):**
  - `parse_message_body`: recursively walks multipart payloads (`text/plain` > `text/html` via stdlib `html.parser` > `snippet`), skips attachments, collapses excessive whitespace, and caps output at `MAX_BODY_CHARS = 3000`.
  - `build_raw_mime`: builds RFC 2822 base64url payloads supporting `to`, `subject`, `body`, `cc`, `bcc`, `in_reply_to`, and `references`.
  - API wrappers: `gmail_service`, `list_messages`, `get_message`, `get_thread`, `send_message`, `create_draft`, `archive_message`.
- **LangChain `StructuredTool`s (`make_tools(credentials)` in `tools.py`):**
  - `search_emails(query="", max_results=10)` — uses `format="metadata"` (`From`, `Subject`, `Date`, `Message-ID`), caps `max_results <= 10`.
  - `read_email(msg_id)` — fetches full message headers + parsed body.
  - `read_thread(thread_id)` — fetches full thread messages.
  - `create_draft(to, subject, body, cc=None, bcc=None, thread_id=None, in_reply_to=None, references=None)`.
  - `send_email(to, subject, body, cc=None, bcc=None, thread_id=None, in_reply_to=None, references=None)`.
  - `archive_email(msg_id)` — removes the `INBOX` label.
- **Safety & concurrency:**
  - All untrusted email fields (`from`, `to`, `cc`, `subject`, `snippet`, `body`) are wrapped via `wrap_untrusted(...)` in `<email_content>\n...\n</email_content>`.
  - `gmail_service(credentials)` is instantiated inside each tool invocation (never shared across tools) to avoid `httplib2` thread-safety errors during parallel LangGraph tool calls.

---

## Agent Brain (Step 5)

Implemented in `backend/app/agent/`:

- **`llm.py`:** `get_llm()` returns `ChatGroq(model=settings.GROQ_MODEL, api_key=settings.GROQ_API_KEY, temperature=0, max_retries=3)`.
- **`prompts.py`:** `build_system_prompt(user_email)` dynamically injects current `YYYY-MM-DD HH:MM UTC`, user email, Gmail `after:YYYY/MM/DD` guidance, concise summary rules, and explicit `<email_content>...</email_content>` prompt-injection warnings.
- **`state.py`:** `AgentState(TypedDict)` with `messages: Annotated[list, add_messages]`.
- **`graph.py`:**
  - Module-level shared `MongoDBSaver` using `get_sync_client()` and `get_sync_db().name`, writing to `langgraph_checkpoints` and `langgraph_checkpoint_writes`.
  - `DEFAULT_RECURSION_LIMIT = 12` and `make_agent_config(thread_id, recursion_limit=DEFAULT_RECURSION_LIMIT)` returning `{"configurable": {"thread_id": thread_id}, "recursion_limit": recursion_limit}`.
  - `build_agent(tools, llm, user_email)` compiles `agent -> execute_tools -> agent` (`ToolNode(tools)`), injecting a fresh `SystemMessage` at runtime without saving it to state, compacting old raw `ToolMessage` payloads transiently via `_compact_messages_for_llm` (`MAX_CONTEXT_CHARS = 18000`, `OLD_TOOL_PREVIEW_CHARS = 200`, `CURRENT_TOOL_MAX_CHARS = 2000`) to stay under Groq's 8K TPM cap while retaining full history in MongoDB checkpoints, and retrying `groq.BadRequestError` (`tool_use_failed`) up to 2 times with a temporary corrective `HumanMessage`.

---

## Approval Flow & Audit Log (Step 6)

Implemented in `backend/app/db/audit.py` and `backend/app/agent/graph.py`:

- **`RISKY_TOOLS`:** `{"send_email", "archive_email"}` — any `AIMessage` requesting a risky tool routes to `"human_approval"` and pauses via `interrupt_before=["human_approval"]`.
- **Tool Error Recovery (`_handle_tool_error`):** `ToolNode(tools, handle_tool_errors=_handle_tool_error)` converts transient Gmail/network exceptions (`ServerNotFoundError`, `socket.gaierror`, `OSError`, `HttpError`) into `ToolMessage(..., status="error")` responses so the checkpoint never gets stuck at `execute_tools`.
- **Audit Logging (`backend/app/db/audit.py`):** `log_audit_sync(user_id, action, payload, status="executed")` writes `{user_id, action, payload, status, created_at}` (naive UTC) to `sync_db.audit_log` whenever a risky tool runs inside `execute_tools` (logging `status="error"` if the tool errored).
- **Resume Helpers (`backend/app/agent/graph.py`):**
  - `get_pending_action(agent, config)` returns `{"tool_calls": [{"id", "name", "args"}, ...]}` when `"human_approval"` is in `state.next`, else `None`.
  - `apply_approval_decision(agent, config, tools, decision, edited_args=None, tool_call_id=None)`:
    - Only `"approve"` and `"edit"` permit execution; `"reject"` or any unclear value maps to `"reject"`.
    - `"edit"` validates `edited_args` against the target tool's Pydantic `args_schema`, replaces the `AIMessage` preserving its exact `id` (`as_node="human_approval"`), and resumes straight to `execute_tools`.
    - `"reject"` inserts a `ToolMessage` for every tool call (`as_node="execute_tools"`) so future turns stay valid without Groq HTTP 400 errors.

---

## Chat API & SSE Contracts (Step 7)

All routes require the HttpOnly `session` cookie (`current_user`). Both `POST /chat` and `POST /chat/resume` enforce Redis rate limiting (`check_rate_limit`, HTTP 429) before returning `StreamingResponse`.

### REST Endpoints & Locked JSON Shapes

- **`GET /conversations`**
  - `200`: `{"conversations": [{"id": str, "title": str, "created_at": str}]}` (newest first, strictly scoped to signed-in user)
- **`GET /conversations/{conversation_id}`**
  - `404` if invalid ObjectId, missing, or not owned by user
  - `200`:
    ```json
    {
      "id": "str",
      "title": "str",
      "created_at": "ISO-8601 UTC str",
      "messages": [
        {
          "id": "str",
          "role": "user | assistant",
          "content": "str",
          "tool_calls": [{"name": "str", "result": "str"}],
          "created_at": "ISO-8601 UTC str"
        }
      ],
      "pending_action": null | {
        "tool_calls": [{"id": "str", "name": "send_email | archive_email", "args": {}}]
      }
    }
    ```
  - Restores `pending_action` via `get_pending_action_by_thread(thread_id)` without requiring Groq or Google OAuth credentials.
- **`DELETE /conversations/{conversation_id}`**
  - `404` if not found/not owned
  - `200`: `{"ok": true}` (deletes conversation, `messages`, `agent_runs`, `langgraph_checkpoints`, and `langgraph_checkpoint_writes`)
- **`POST /chat`**
  - Request body: `{"conversation_id": str | null, "message": str}` (`422` if blank/whitespace)
  - Errors before stream: `401` (`reconnect_google`), `404` (`Conversation not found`), `409` (`pending_approval_required`), `429` (rate limit)
  - `200`: `text/event-stream` (`Cache-Control: no-cache, no-transform`, `X-Accel-Buffering: no`, `Connection: keep-alive`)
- **`POST /chat/resume`**
  - Request body: `{"conversation_id": str, "decision": "approve | edit | reject", "edited_args": dict | null, "tool_call_id": str | null}`
  - Errors before stream: `400` (no pending approval / invalid `edited_args`), `401`, `404`, `429`
  - `200`: `text/event-stream`

### Locked SSE Events & Payloads

Each frame follows `event: <name>\ndata: <json>\n\n`:

| Event | Data Payload | Notes |
|-------|--------------|-------|
| `conversation` | `{"id": str, "title": str}` | First event on `POST /chat` |
| `tool_call` | `{"id": str, "name": str, "args": dict}` | Emitted only for non-risky tools |
| `tool_result` | `{"name": str}` | Emitted when `execute_tools` completes a tool |
| `message` | `{"text": str}` | Final assistant reply text |
| `pending_action` | `{"tool_calls": [{"id": str, "name": str, "args": dict}]}` | Emitted when paused at `human_approval` |
| `error` | `{"message": "Something went wrong while processing your request."}` | Sanitized error on unexpected failure |
| `done` | `{}` | Always emitted last (`finally`) |

---

## Frontend (Step 8)

Implemented in `frontend/`:

- **Environment (`frontend/.env.example` → copy to `frontend/.env.local`):**
  - `NEXT_PUBLIC_API_URL=http://localhost:8000`
  - Calls FastAPI directly with `credentials: "include"` (no Next.js rewrite proxy, so SSE chunks stream immediately without buffering).
- **API & SSE Client (`lib/types.ts`, `lib/api.ts`):**
  - Typed REST helpers (`getMe`, `logout`, `listConversations`, `getConversation`, `deleteConversation`) and streaming POST SSE reader (`streamChat`, `streamResume`) handling chunk boundaries (`\n\n` / `\r\n\r\n`) and HTTP 401/409/429 errors before reading the stream.
- **Pages & Components (`app/` & `components/`):**
  - `app/page.tsx`: redirects `/` → `/dashboard`.
  - `app/login/page.tsx`: Google login link + `<Suspense>` `useSearchParams()` error banners (`consent_denied`, `missing_gmail_scope`).
  - `app/dashboard/page.tsx`: checks `getMe()` (redirects to `/login` on 401), restores `?c=<conversation_id>` messages and active `pending_action` across reloads, and coordinates `Sidebar`, `ReconnectBanner`, `ChatPanel` (with inline failed-turn Retry/Dismiss and no duplicate user bubbles), and `ApprovalCard` (`react-markdown` without raw HTML).
- **Post-Step 8 UX Polish:**
  - `prompts.py` + `send_email` description instruct calling `send_email` immediately on send requests so the interactive Approval Card triggers directly.
  - `chats.py` (`save_message_sync` returning `ObjectId`, `delete_message_sync`) + `routes/chat.py` clean up orphaned failed user messages from MongoDB when a stream aborts before any assistant reply or pending approval.

---

## Security & Account Deletion (Step 9)

- **Origin & CORS (`backend/app/main.py`):**
  - `verify_origin_middleware` checks `Origin` (or `Referer` origin) against `settings.FRONTEND_URL` on all `POST`, `PUT`, `PATCH`, and `DELETE` requests (returning `403 {"detail": "Invalid origin"}` on mismatch, and requiring an origin header when `settings.is_prod` is `True`).
  - `CORSMiddleware` strictly limits `allow_origins=[settings.FRONTEND_URL]` with `allow_credentials=True`.
- **Full Account Deletion (`DELETE /auth/account`):**
  - `revoke_google_token(token)` in `app/auth/google_oauth.py` POSTs to `https://oauth2.googleapis.com/revoke` without blocking deletion if already revoked/expired.
  - `delete_user_completely(user_id)` in `app/db/users.py` deletes all matching documents across `users`, `conversations`, `messages`, `agent_runs`, `audit_log`, `langgraph_checkpoints`, and `langgraph_checkpoint_writes`.
  - `DELETE /auth/account` revokes the token, wipes all data, clears the `session` cookie, and returns `{"ok": true}`.
- **Frontend Privacy & Account Deletion:**
  - `frontend/app/privacy/page.tsx` provides the public Privacy Policy.
  - `Sidebar.tsx` + `dashboard/page.tsx` add a **Delete Account** confirmation flow calling `deleteAccount()` (`DELETE /auth/account`) and redirecting to `/login`, plus a footer link to `/privacy`.

---

## What's Next: Step 10 — Deploy

- Backend on Fly.io or Render + MongoDB Atlas + managed Redis
- Frontend on Vercel (`app.` subdomain) + production `api.` subdomain (`Secure` cookies enabled via `https://`)
- Production Google OAuth redirect URI + Sentry error tracking
