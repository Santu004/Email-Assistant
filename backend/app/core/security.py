"""
Security helpers:
  - Fernet symmetric encryption for Google tokens at rest
  - JWT-based HttpOnly session cookies
"""

from datetime import datetime, timedelta, timezone

import jwt
from cryptography.fernet import Fernet
from fastapi import Response

from app.core.config import settings

# ═══════════════════════════════════════════════════════════════════
# Fernet token encryption
# ═══════════════════════════════════════════════════════════════════

_fernet: Fernet | None = None


def _get_fernet() -> Fernet:
    global _fernet
    if _fernet is None:
        if not settings.TOKEN_ENCRYPTION_KEY:
            raise RuntimeError(
                "TOKEN_ENCRYPTION_KEY is not configured. "
                'Generate one with: python -c "from cryptography.fernet import '
                "Fernet; print(Fernet.generate_key().decode())\""
            )
        _fernet = Fernet(settings.TOKEN_ENCRYPTION_KEY.encode())
    return _fernet


def encrypt_token(plaintext: str) -> bytes:
    """Encrypt a plaintext token string → encrypted bytes for DB storage."""
    return _get_fernet().encrypt(plaintext.encode())


def decrypt_token(encrypted: bytes) -> str:
    """Decrypt stored bytes → plaintext token string."""
    return _get_fernet().decrypt(encrypted).decode()


# ═══════════════════════════════════════════════════════════════════
# JWT session helpers (HttpOnly cookie)
# ═══════════════════════════════════════════════════════════════════

_JWT_ALGORITHM = "HS256"


def create_session_token(user_id: str, email: str) -> str:
    """Create a signed JWT encoding the user's session."""
    now = datetime.now(timezone.utc)
    payload = {
        "sub": user_id,
        "email": email,
        "iat": now,
        "exp": now + timedelta(hours=settings.JWT_EXPIRY_HOURS),
    }
    return jwt.encode(payload, settings.JWT_SECRET, algorithm=_JWT_ALGORITHM)


def decode_session_token(token: str) -> dict:
    """Decode and verify a session JWT.  Raises jwt.ExpiredSignatureError
    or jwt.InvalidTokenError on failure."""
    return jwt.decode(token, settings.JWT_SECRET, algorithms=[_JWT_ALGORITHM])


_COOKIE_NAME = "session"


def set_session_cookie(response: Response, token: str) -> None:
    """Set the session JWT as an HttpOnly cookie on *response*."""
    response.set_cookie(
        key=_COOKIE_NAME,
        value=token,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        max_age=settings.JWT_EXPIRY_HOURS * 3600,
        path="/",
    )


def clear_session_cookie(response: Response) -> None:
    """Remove the session cookie."""
    response.delete_cookie(
        key=_COOKIE_NAME,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )
