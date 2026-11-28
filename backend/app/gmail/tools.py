"""
LangChain StructuredTools for Gmail operations with prompt-injection wrapping.
"""

import json

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from app.gmail.client import (
    archive_message,
    build_raw_mime,
    create_draft as gmail_create_draft,
    extract_headers,
    get_message,
    get_thread,
    gmail_service,
    list_messages,
    parse_message_body,
    send_message,
)

_SEARCH_METADATA_HEADERS = ["From", "Subject", "Date", "Message-ID"]
_MAX_SEARCH_RESULTS = 10


def wrap_untrusted(text: str) -> str:
    """Wrap untrusted email text so the agent treats it strictly as data."""
    safe_text = text or ""
    return f"<email_content>\n{safe_text}\n</email_content>"


def _format_message_detail(message: dict) -> dict:
    """Extract metadata and wrapped untrusted fields for a full message."""
    payload = message.get("payload") or {}
    headers = extract_headers(payload)

    entry: dict = {
        "id": message.get("id", ""),
        "thread_id": message.get("threadId", ""),
        "message_id": headers.get("message-id", ""),
        "references": headers.get("references", ""),
        "date": headers.get("date", ""),
        "from": wrap_untrusted(headers.get("from", "")),
        "to": wrap_untrusted(headers.get("to", "")),
        "subject": wrap_untrusted(headers.get("subject", "")),
        "labels": message.get("labelIds", []),
        "body": wrap_untrusted(parse_message_body(message)),
    }
    if headers.get("cc"):
        entry["cc"] = wrap_untrusted(headers["cc"])
    return entry


# ═══════════════════════════════════════════════════════════════════
# Pydantic tool input schemas
# ═══════════════════════════════════════════════════════════════════


class SearchEmailsInput(BaseModel):
    query: str = Field(
        default="",
        description=(
            "Gmail search query syntax (e.g., 'is:unread', 'from:alice@example.com', "
            "'newer_than:2d'). Empty string returns recent messages."
        ),
    )
    max_results: int = Field(
        default=10,
        description="Maximum number of messages to return (capped at 10).",
    )


class ReadEmailInput(BaseModel):
    msg_id: str = Field(..., description="The Gmail message ID to read.")


class ReadThreadInput(BaseModel):
    thread_id: str = Field(..., description="The Gmail thread ID to read.")


class CreateDraftInput(BaseModel):
    to: str = Field(..., description="Recipient email address(es).")
    subject: str = Field(..., description="Email subject line.")
    body: str = Field(..., description="Plain-text email body.")
    cc: str | None = Field(default=None, description="Optional CC recipient(s).")
    bcc: str | None = Field(default=None, description="Optional BCC recipient(s).")
    thread_id: str | None = Field(
        default=None,
        description="Optional Gmail thread ID when drafting an in-thread reply.",
    )
    in_reply_to: str | None = Field(
        default=None,
        description="Optional Message-ID header of the email being replied to.",
    )
    references: str | None = Field(
        default=None,
        description="Optional References header for in-thread reply drafts.",
    )


class SendEmailInput(BaseModel):
    to: str = Field(..., description="Recipient email address(es).")
    subject: str = Field(..., description="Email subject line.")
    body: str = Field(..., description="Plain-text email body.")
    cc: str | None = Field(default=None, description="Optional CC recipient(s).")
    bcc: str | None = Field(default=None, description="Optional BCC recipient(s).")
    thread_id: str | None = Field(
        default=None,
        description="Optional Gmail thread ID for in-thread replies.",
    )
    in_reply_to: str | None = Field(
        default=None,
        description="Optional Message-ID header of the email being replied to.",
    )
    references: str | None = Field(
        default=None,
        description="Optional References header for true in-thread replies.",
    )


class ArchiveEmailInput(BaseModel):
    msg_id: str = Field(
        ...,
        description="The Gmail message ID to archive (removes the INBOX label).",
    )


# ═══════════════════════════════════════════════════════════════════
# Tool factory
# ═══════════════════════════════════════════════════════════════════


def make_tools(credentials) -> list[StructuredTool]:
    """Create the 6 Gmail LangChain StructuredTools bound to *credentials*.

    Each tool instantiates its own `gmail_service(credentials)` per call so
    parallel LangGraph tool executions never share non-thread-safe httplib2 clients.
    """

    def _search_emails(query: str = "", max_results: int = 10) -> str:
        limit = max(1, min(max_results, _MAX_SEARCH_RESULTS))
        service = gmail_service(credentials)
        refs = list_messages(service, query=query, max_results=limit)
        if not refs:
            return json.dumps([])

        results = []
        for ref in refs:
            msg = get_message(
                service,
                ref["id"],
                fmt="metadata",
                metadata_headers=_SEARCH_METADATA_HEADERS,
            )
            headers = extract_headers(msg.get("payload") or {})
            results.append(
                {
                    "id": msg.get("id", ""),
                    "thread_id": msg.get("threadId", ""),
                    "date": headers.get("date", ""),
                    "message_id": headers.get("message-id", ""),
                    "from": wrap_untrusted(headers.get("from", "")),
                    "subject": wrap_untrusted(headers.get("subject", "")),
                    "snippet": wrap_untrusted(msg.get("snippet", "")),
                }
            )
        return json.dumps(results, indent=2, ensure_ascii=False)

    def _read_email(msg_id: str) -> str:
        service = gmail_service(credentials)
        msg = get_message(service, msg_id, fmt="full")
        return json.dumps(
            _format_message_detail(msg), indent=2, ensure_ascii=False
        )

    def _read_thread(thread_id: str) -> str:
        service = gmail_service(credentials)
        thread = get_thread(service, thread_id)
        messages = [
            _format_message_detail(m) for m in thread.get("messages") or []
        ]
        return json.dumps(
            {
                "thread_id": thread.get("id", thread_id),
                "messages": messages,
            },
            indent=2,
            ensure_ascii=False,
        )

    def _create_draft(
        to: str,
        subject: str,
        body: str,
        cc: str | None = None,
        bcc: str | None = None,
        thread_id: str | None = None,
        in_reply_to: str | None = None,
        references: str | None = None,
    ) -> str:
        service = gmail_service(credentials)
        raw_mime = build_raw_mime(
            to=to,
            subject=subject,
            body=body,
            cc=cc,
            bcc=bcc,
            in_reply_to=in_reply_to,
            references=references,
        )
        draft = gmail_create_draft(service, raw_mime, thread_id=thread_id)
        draft_msg = draft.get("message") or {}
        return json.dumps(
            {
                "draft_id": draft.get("id", ""),
                "message_id": draft_msg.get("id", ""),
                "thread_id": draft_msg.get("threadId", ""),
                "status": "draft_created",
            },
            ensure_ascii=False,
        )

    def _send_email(
        to: str,
        subject: str,
        body: str,
        cc: str | None = None,
        bcc: str | None = None,
        thread_id: str | None = None,
        in_reply_to: str | None = None,
        references: str | None = None,
    ) -> str:
        service = gmail_service(credentials)
        raw_mime = build_raw_mime(
            to=to,
            subject=subject,
            body=body,
            cc=cc,
            bcc=bcc,
            in_reply_to=in_reply_to,
            references=references,
        )
        sent = send_message(service, raw_mime, thread_id=thread_id)
        return json.dumps(
            {
                "message_id": sent.get("id", ""),
                "thread_id": sent.get("threadId", ""),
                "label_ids": sent.get("labelIds", []),
                "status": "sent",
            },
            ensure_ascii=False,
        )

    def _archive_email(msg_id: str) -> str:
        service = gmail_service(credentials)
        result = archive_message(service, msg_id)
        return json.dumps(
            {
                "message_id": result.get("id", msg_id),
                "label_ids": result.get("labelIds", []),
                "status": "archived",
            },
            ensure_ascii=False,
        )

    return [
        StructuredTool.from_function(
            func=_search_emails,
            name="search_emails",
            description=(
                "Search Gmail messages using Gmail query syntax (e.g. 'is:unread', "
                "'from:alice@example.com'). Returns up to 10 results with IDs, "
                "headers, and wrapped untrusted subject/snippet fields."
            ),
            args_schema=SearchEmailsInput,
        ),
        StructuredTool.from_function(
            func=_read_email,
            name="read_email",
            description=(
                "Read the full headers and body of a single email by its message ID. "
                "Untrusted email fields are wrapped in <email_content> tags."
            ),
            args_schema=ReadEmailInput,
        ),
        StructuredTool.from_function(
            func=_read_thread,
            name="read_thread",
            description=(
                "Read all messages in an email thread by thread ID. "
                "Untrusted email fields are wrapped in <email_content> tags."
            ),
            args_schema=ReadThreadInput,
        ),
        StructuredTool.from_function(
            func=_create_draft,
            name="create_draft",
            description=(
                "Create a Gmail draft email (never sends it). Supports optional "
                "cc, bcc, thread_id, in_reply_to, and references."
            ),
            args_schema=CreateDraftInput,
        ),
        StructuredTool.from_function(
            func=_send_email,
            name="send_email",
            description=(
                "Send an email on the user's behalf. The app automatically pauses "
                "and shows an interactive approval/edit card to the user before "
                "sending, so call this directly when the user asks to send an email."
            ),
            args_schema=SendEmailInput,
        ),
        StructuredTool.from_function(
            func=_archive_email,
            name="archive_email",
            description=(
                "Archive a Gmail message by removing the INBOX label."
            ),
            args_schema=ArchiveEmailInput,
        ),
    ]
