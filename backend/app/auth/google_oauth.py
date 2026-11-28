"""
Google OAuth 2.0 flow (PKCE), userinfo lookup, and credential lifecycle.
"""

import asyncio
import logging
import os
from datetime import timezone

# Allow oauthlib to accept a subset of scopes on token exchange so our
# callback can explicitly inspect creds.scopes and reject missing gmail.modify.
os.environ.setdefault("OAUTHLIB_RELAX_TOKEN_SCOPE", "1")

import httpx
from fastapi import HTTPException, status
from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request as GoogleRequest
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow
from googleapiclient.discovery import build

from app.core.config import settings
from app.core.security import decrypt_token, encrypt_token
from app.db.users import mark_needs_reauth, update_access_token

GMAIL_MODIFY_SCOPE = "https://www.googleapis.com/auth/gmail.modify"

SCOPES = [
    "openid",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/userinfo.profile",
    GMAIL_MODIFY_SCOPE,
]

REDIRECT_URI = f"{settings.BACKEND_URL}/auth/callback"

_AUTH_URI = "https://accounts.google.com/o/oauth2/auth"
_TOKEN_URI = "https://oauth2.googleapis.com/token"
_REVOKE_URI = "https://oauth2.googleapis.com/revoke"

logger = logging.getLogger(__name__)


def build_flow(
    state: str | None = None,
    code_verifier: str | None = None,
) -> Flow:
    """Create a Google OAuth Flow configured with canonical scopes and PKCE.

    Generates a fresh PKCE code_verifier on login (`code_verifier=None`) and
    reuses the stored `code_verifier` during the callback token exchange.
    """
    client_config = {
        "web": {
            "client_id": settings.GOOGLE_CLIENT_ID,
            "client_secret": settings.GOOGLE_CLIENT_SECRET,
            "auth_uri": _AUTH_URI,
            "token_uri": _TOKEN_URI,
            "redirect_uris": [REDIRECT_URI],
        }
    }
    return Flow.from_client_config(
        client_config,
        scopes=SCOPES,
        state=state,
        redirect_uri=REDIRECT_URI,
        code_verifier=code_verifier,
        autogenerate_code_verifier=(code_verifier is None),
    )


def get_userinfo(creds: Credentials) -> dict:
    """Fetch the authenticated Google user's profile (`email`, `name`, etc.)."""
    service = build("oauth2", "v2", credentials=creds, cache_discovery=False)
    return service.userinfo().get().execute()


async def get_credentials(user: dict) -> Credentials:
    """Build Google Credentials for *user*, refreshing when expired.

    Persists any refreshed access token back to MongoDB. If the refresh token
    is missing or revoked (`RefreshError`), flags `needs_reauth=True` and
    raises HTTP 401 (`reconnect_google`).
    """
    enc_access = user.get("encrypted_access_token")
    enc_refresh = user.get("encrypted_refresh_token")

    access_token = decrypt_token(enc_access) if enc_access else None
    refresh_token = decrypt_token(enc_refresh) if enc_refresh else None

    # google-auth compares Credentials.expiry against naive UTC utcnow().
    expiry = user.get("token_expiry")
    if expiry is not None and expiry.tzinfo is not None:
        expiry = expiry.astimezone(timezone.utc).replace(tzinfo=None)

    creds = Credentials(
        token=access_token,
        refresh_token=refresh_token,
        token_uri=_TOKEN_URI,
        client_id=settings.GOOGLE_CLIENT_ID,
        client_secret=settings.GOOGLE_CLIENT_SECRET,
        scopes=SCOPES,
        expiry=expiry,
    )

    if not creds.valid:
        if not creds.refresh_token:
            await mark_needs_reauth(user["_id"])
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="reconnect_google",
            )

        try:
            await asyncio.to_thread(creds.refresh, GoogleRequest())
        except RefreshError as exc:
            await mark_needs_reauth(user["_id"])
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="reconnect_google",
            ) from exc

        await update_access_token(
            user["_id"],
            encrypt_token(creds.token),
            creds.expiry,
        )

    return creds


async def revoke_google_token(token: str) -> bool:
    """Revoke a Google OAuth token cleanly without blocking account deletion."""
    if not token:
        return False
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(_REVOKE_URI, data={"token": token})
        if resp.status_code == 200:
            return True
        logger.warning(
            "Google token revocation returned status %s: %s",
            resp.status_code,
            resp.text,
        )
        return False
    except Exception:
        logger.exception("Failed to contact Google token revocation endpoint")
        return False
