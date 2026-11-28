"""
Gmail API v1 wrappers, MIME payload parser, and RFC 2822 MIME message builder.
"""

import base64
import re
from email.message import EmailMessage
from html.parser import HTMLParser

from googleapiclient.discovery import build

MAX_BODY_CHARS = 3000
_TRUNCATION_SUFFIX = "...[truncated]"


def gmail_service(credentials):
    """Build a fresh Gmail API v1 Resource for *credentials*."""
    return build("gmail", "v1", credentials=credentials, cache_discovery=False)


# ═══════════════════════════════════════════════════════════════════
# Gmail API wrappers
# ═══════════════════════════════════════════════════════════════════


def list_messages(service, query: str = "", max_results: int = 10) -> list[dict]:
    """List message references matching *query* (up to *max_results*)."""
    kwargs: dict = {"userId": "me", "maxResults": max_results}
    if query:
        kwargs["q"] = query
    response = service.users().messages().list(**kwargs).execute()
    return response.get("messages", [])


def get_message(
    service,
    msg_id: str,
    fmt: str = "full",
    metadata_headers: list[str] | None = None,
) -> dict:
    """Fetch a single Gmail message by *msg_id* in the requested format."""
    kwargs: dict = {"userId": "me", "id": msg_id, "format": fmt}
    if metadata_headers:
        kwargs["metadataHeaders"] = metadata_headers
    return service.users().messages().get(**kwargs).execute()


def get_thread(service, thread_id: str) -> dict:
    """Fetch an entire Gmail thread by *thread_id*."""
    return (
        service.users()
        .threads()
        .get(userId="me", id=thread_id, format="full")
        .execute()
    )


def send_message(
    service,
    raw_mime: str,
    thread_id: str | None = None,
) -> dict:
    """Send a base64url-encoded RFC 2822 MIME message."""
    body: dict = {"raw": raw_mime}
    if thread_id:
        body["threadId"] = thread_id
    return service.users().messages().send(userId="me", body=body).execute()


def create_draft(
    service,
    raw_mime: str,
    thread_id: str | None = None,
) -> dict:
    """Create a Gmail draft from a base64url-encoded RFC 2822 MIME message."""
    message: dict = {"raw": raw_mime}
    if thread_id:
        message["threadId"] = thread_id
    return (
        service.users()
        .drafts()
        .create(userId="me", body={"message": message})
        .execute()
    )


def archive_message(service, msg_id: str) -> dict:
    """Archive a message by removing the `INBOX` label."""
    return (
        service.users()
        .messages()
        .modify(
            userId="me",
            id=msg_id,
            body={"removeLabelIds": ["INBOX"]},
        )
        .execute()
    )


# ═══════════════════════════════════════════════════════════════════
# MIME parser & HTML stripping helpers
# ═══════════════════════════════════════════════════════════════════


class _HTMLTextExtractor(HTMLParser):
    """Stdlib HTML-to-text parser ignoring script/style/head blocks."""

    _IGNORE_TAGS = {"script", "style", "head"}
    _BLOCK_TAGS = {
        "p",
        "div",
        "br",
        "li",
        "tr",
        "td",
        "th",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "blockquote",
        "hr",
    }

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._chunks: list[str] = []
        self._ignore_depth = 0

    def handle_starttag(self, tag: str, attrs) -> None:
        tag_lower = tag.lower()
        if tag_lower in self._IGNORE_TAGS:
            self._ignore_depth += 1
        elif self._ignore_depth == 0 and tag_lower in self._BLOCK_TAGS:
            self._chunks.append("\n")

    def handle_endtag(self, tag: str) -> None:
        tag_lower = tag.lower()
        if tag_lower in self._IGNORE_TAGS and self._ignore_depth > 0:
            self._ignore_depth -= 1
        elif self._ignore_depth == 0 and tag_lower in self._BLOCK_TAGS:
            self._chunks.append("\n")

    def handle_data(self, data: str) -> None:
        if self._ignore_depth == 0 and data:
            self._chunks.append(data)

    def get_text(self) -> str:
        return "".join(self._chunks)


def strip_html(html_text: str) -> str:
    """Strip HTML tags and decode entities using stdlib html.parser."""
    extractor = _HTMLTextExtractor()
    extractor.feed(html_text)
    extractor.close()
    return extractor.get_text()


def _decode_b64url(data: str) -> str:
    """Decode Gmail URL-safe base64 payload bytes into UTF-8 text."""
    if not data:
        return ""
    padded = data + "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(padded.encode("ascii")).decode(
        "utf-8", errors="replace"
    )


def _walk_parts(
    part: dict,
    plain_parts: list[str],
    html_parts: list[str],
) -> None:
    """Recursively collect text/plain and text/html non-attachment parts."""
    if not part:
        return

    mime_type = (part.get("mimeType") or "").split(";")[0].strip().lower()
    subparts = part.get("parts") or []

    if subparts:
        for subpart in subparts:
            _walk_parts(subpart, plain_parts, html_parts)
        return

    # Skip file attachments even if they happen to have text/* MIME types.
    if part.get("filename"):
        return

    data = (part.get("body") or {}).get("data")
    if not data:
        return

    if mime_type == "text/plain":
        plain_parts.append(_decode_b64url(data))
    elif mime_type == "text/html":
        html_parts.append(_decode_b64url(data))


def _clean_and_truncate(text: str, max_chars: int = MAX_BODY_CHARS) -> str:
    """Collapse excessive whitespace and cap body length at *max_chars*."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    normalized = re.sub(r"[^\S\n]+", " ", normalized)
    normalized = re.sub(r" *\n *", "\n", normalized)
    normalized = re.sub(r"\n{3,}", "\n\n", normalized).strip()

    if len(normalized) <= max_chars:
        return normalized

    cutoff = max(0, max_chars - len(_TRUNCATION_SUFFIX))
    return normalized[:cutoff] + _TRUNCATION_SUFFIX


def extract_headers(payload: dict) -> dict[str, str]:
    """Return lowercase-keyed header map from a Gmail message payload."""
    headers: dict[str, str] = {}
    for header in payload.get("headers") or []:
        name = header.get("name")
        value = header.get("value")
        if name and value is not None:
            headers[name.lower()] = value
    return headers


def parse_message_body(message: dict) -> str:
    """Extract clean message text: text/plain > text/html > snippet, max 3000 chars."""
    payload = message.get("payload") or {}
    plain_parts: list[str] = []
    html_parts: list[str] = []

    _walk_parts(payload, plain_parts, html_parts)

    if plain_parts:
        plain_cleaned = _clean_and_truncate("\n\n".join(plain_parts))
        if plain_cleaned:
            return plain_cleaned

    if html_parts:
        html_stripped = strip_html("\n\n".join(html_parts))
        html_cleaned = _clean_and_truncate(html_stripped)
        if html_cleaned:
            return html_cleaned

    return _clean_and_truncate(message.get("snippet") or "")


# ═══════════════════════════════════════════════════════════════════
# MIME builder helper
# ═══════════════════════════════════════════════════════════════════


def build_raw_mime(
    to: str,
    subject: str,
    body: str,
    cc: str | None = None,
    bcc: str | None = None,
    in_reply_to: str | None = None,
    references: str | None = None,
) -> str:
    """Build a base64url-encoded RFC 2822 MIME message string."""
    msg = EmailMessage()
    msg["To"] = to
    msg["Subject"] = subject
    if cc:
        msg["Cc"] = cc
    if bcc:
        msg["Bcc"] = bcc
    if in_reply_to:
        msg["In-Reply-To"] = in_reply_to
    if references:
        msg["References"] = references
    msg.set_content(body)
    return base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")
