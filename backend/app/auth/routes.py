"""
Authentication HTTP routes (`/auth/login`, `/auth/callback`, `/auth/me`, `/auth/logout`).
"""

import asyncio
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Response, status
from fastapi.responses import RedirectResponse
from oauthlib.oauth2 import OAuth2Error

from app.auth.deps import current_user
from app.auth.google_oauth import (
    GMAIL_MODIFY_SCOPE,
    build_flow,
    get_userinfo,
    revoke_google_token,
)
from app.core.config import settings
from app.core.security import (
    clear_session_cookie,
    create_session_token,
    decrypt_token,
    encrypt_token,
    set_session_cookie,
)
from app.db.mongo import oauth_states_col
from app.db.users import delete_user_completely, upsert_user

auth_router = APIRouter(prefix="/auth", tags=["auth"])

_STATE_TTL_SECONDS = 600


@auth_router.get("/login")
async def login():
    """Initiate Google OAuth 2.0 PKCE login and redirect to Google consent."""
    flow = build_flow()
    authorization_url, state = flow.authorization_url(
        access_type="offline",
        prompt="consent",
    )
    await oauth_states_col().insert_one(
        {
            "state": state,
            "code_verifier": flow.code_verifier,
            "created_at": datetime.now(timezone.utc),
        }
    )
    return RedirectResponse(
        url=authorization_url,
        status_code=status.HTTP_302_FOUND,
    )


@auth_router.get("/callback")
async def callback(
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
):
    """Handle Google's OAuth callback, verify state and scopes, and set session cookie."""
    frontend_url = settings.FRONTEND_URL.rstrip("/")

    if error == "access_denied":
        if state:
            await oauth_states_col().find_one_and_delete({"state": state})
        return RedirectResponse(
            url=f"{frontend_url}/login?error=consent_denied",
            status_code=status.HTTP_302_FOUND,
        )

    if error:
        if state:
            await oauth_states_col().find_one_and_delete({"state": state})
        return RedirectResponse(
            url=f"{frontend_url}/login?error=oauth_error",
            status_code=status.HTTP_302_FOUND,
        )

    if not state:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Missing OAuth state",
        )

    state_doc = await oauth_states_col().find_one_and_delete({"state": state})
    if not state_doc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or already-used OAuth state",
        )

    created_at = state_doc.get("created_at")
    if created_at is not None:
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=timezone.utc)
        if (datetime.now(timezone.utc) - created_at).total_seconds() > _STATE_TTL_SECONDS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Expired OAuth state",
            )

    if not code:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Missing authorization code",
        )

    flow = build_flow(
        state=state,
        code_verifier=state_doc.get("code_verifier"),
    )
    try:
        await asyncio.to_thread(flow.fetch_token, code=code)
    except OAuth2Error as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="OAuth token exchange failed",
        ) from exc

    creds = flow.credentials
    granted_scopes = set(creds.scopes or [])
    if GMAIL_MODIFY_SCOPE not in granted_scopes:
        return RedirectResponse(
            url=f"{frontend_url}/login?error=missing_gmail_scope",
            status_code=status.HTTP_302_FOUND,
        )

    if not creds.token:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Missing access token from Google",
        )

    userinfo = await asyncio.to_thread(get_userinfo, creds)
    email = userinfo.get("email")
    if not email:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Google account email unavailable",
        )
    name = userinfo.get("name") or email.split("@")[0]

    access_enc = encrypt_token(creds.token)
    refresh_enc = (
        encrypt_token(creds.refresh_token) if creds.refresh_token else None
    )
    user = await upsert_user(
        email=email,
        name=name,
        access_enc=access_enc,
        refresh_enc=refresh_enc,
        expiry=creds.expiry,
    )

    session_token = create_session_token(
        user_id=str(user["_id"]),
        email=user["email"],
    )
    response = RedirectResponse(
        url=f"{frontend_url}/dashboard",
        status_code=status.HTTP_302_FOUND,
    )
    set_session_cookie(response, session_token)
    return response


@auth_router.get("/me")
async def me(user: dict = Depends(current_user)):
    """Return the currently authenticated user's profile and re-auth status."""
    return {
        "email": user["email"],
        "name": user.get("name", ""),
        "needs_reauth": bool(user.get("needs_reauth", False)),
    }


@auth_router.post("/logout")
async def logout(response: Response):
    """Clear the HttpOnly session cookie."""
    clear_session_cookie(response)
    return {"ok": True}


@auth_router.delete("/account")
async def delete_account(
    response: Response,
    user: dict = Depends(current_user),
):
    """Revoke Google OAuth access, wipe all user data, and clear session cookie."""
    enc_token = user.get("encrypted_refresh_token") or user.get(
        "encrypted_access_token"
    )
    if enc_token:
        try:
            plaintext = decrypt_token(enc_token)
            await revoke_google_token(plaintext)
        except Exception:
            pass

    await delete_user_completely(user["_id"])
    clear_session_cookie(response)
    return {"ok": True}
