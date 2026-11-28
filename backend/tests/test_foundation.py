"""
Unit tests for Step 2 — Backend Foundation.

Covers:
  1. Fernet encrypt/decrypt round-trip + invalid-token handling
  2. JWT session token create / decode / expiration
  3. Redis rate limiter blocking the (limit+1)th call

Run from backend/:
    pytest tests/ -v
"""

import time
from unittest.mock import patch

import pytest

# ═══════════════════════════════════════════════════════════════════
# Fixtures — override settings BEFORE importing any app modules
# ═══════════════════════════════════════════════════════════════════

# Generate deterministic test keys once
from cryptography.fernet import Fernet

_TEST_FERNET_KEY = Fernet.generate_key().decode()
_TEST_JWT_SECRET = "test-jwt-secret-at-least-32-chars-long!!"


@pytest.fixture(autouse=True)
def _patch_settings():
    """Patch settings for every test so no real .env is needed."""
    from app.core.config import settings

    with (
        patch.object(settings, "TOKEN_ENCRYPTION_KEY", _TEST_FERNET_KEY),
        patch.object(settings, "JWT_SECRET", _TEST_JWT_SECRET),
        patch.object(settings, "JWT_EXPIRY_HOURS", 1),
        patch.object(settings, "BACKEND_URL", "http://localhost:8000"),
    ):
        # Reset cached Fernet instance so it picks up the test key
        import app.core.security as sec
        sec._fernet = None
        yield
        sec._fernet = None


# ═══════════════════════════════════════════════════════════════════
# 1. Fernet encryption
# ═══════════════════════════════════════════════════════════════════


class TestFernetEncryption:
    def test_round_trip(self):
        from app.core.security import encrypt_token, decrypt_token

        original = "ya29.a0AfH6SMA_some_google_access_token"
        encrypted = encrypt_token(original)
        assert isinstance(encrypted, bytes)
        assert encrypted != original.encode()
        assert decrypt_token(encrypted) == original

    def test_different_ciphertexts(self):
        """Fernet includes a timestamp + IV, so encrypting the same
        plaintext twice must produce different ciphertexts."""
        from app.core.security import encrypt_token

        a = encrypt_token("same-token")
        b = encrypt_token("same-token")
        assert a != b

    def test_invalid_token_raises(self):
        from cryptography.fernet import InvalidToken
        from app.core.security import decrypt_token

        with pytest.raises(InvalidToken):
            decrypt_token(b"not-valid-ciphertext")

    def test_missing_key_raises(self):
        from app.core.security import encrypt_token
        import app.core.security as sec

        with patch.object(sec.settings, "TOKEN_ENCRYPTION_KEY", ""):
            sec._fernet = None
            with pytest.raises(RuntimeError, match="TOKEN_ENCRYPTION_KEY"):
                encrypt_token("anything")


# ═══════════════════════════════════════════════════════════════════
# 2. JWT session cookies
# ═══════════════════════════════════════════════════════════════════


class TestJWT:
    def test_create_and_decode(self):
        from app.core.security import create_session_token, decode_session_token

        token = create_session_token("user-123", "user@example.com")
        payload = decode_session_token(token)
        assert payload["sub"] == "user-123"
        assert payload["email"] == "user@example.com"
        assert "exp" in payload
        assert "iat" in payload

    def test_expired_token_raises(self):
        import jwt as pyjwt
        from app.core.security import create_session_token, decode_session_token
        from app.core.config import settings

        with patch.object(settings, "JWT_EXPIRY_HOURS", 0):
            token = create_session_token("user-123", "u@ex.com")

        # Token was created with 0-hour expiry → already expired
        with pytest.raises(pyjwt.ExpiredSignatureError):
            decode_session_token(token)

    def test_tampered_token_raises(self):
        import jwt as pyjwt
        from app.core.security import create_session_token, decode_session_token

        token = create_session_token("user-123", "u@ex.com")
        # Flip a character in the payload section
        parts = token.split(".")
        parts[1] = parts[1][::-1]  # reverse payload
        tampered = ".".join(parts)

        with pytest.raises(pyjwt.InvalidTokenError):
            decode_session_token(tampered)

    def test_set_and_clear_cookie(self):
        from unittest.mock import MagicMock
        from app.core.security import set_session_cookie, clear_session_cookie

        response = MagicMock()
        set_session_cookie(response, "tok123")
        response.set_cookie.assert_called_once()
        kwargs = response.set_cookie.call_args.kwargs
        assert kwargs["key"] == "session"
        assert kwargs["value"] == "tok123"
        assert kwargs["httponly"] is True
        assert kwargs["secure"] is False  # localhost → not prod
        assert kwargs["samesite"] == "lax"

        clear_session_cookie(response)
        response.delete_cookie.assert_called_once()


# ═══════════════════════════════════════════════════════════════════
# 3. Redis rate limiter
# ═══════════════════════════════════════════════════════════════════


class TestRateLimiter:
    @pytest.fixture()
    def _fake_redis(self, monkeypatch):
        """Replace the real Redis with a dict-based fake that supports
        pipeline().incr() / expire()."""
        store: dict[str, int] = {}
        ttls: dict[str, int] = {}

        class FakePipeline:
            def __init__(self):
                self._ops: list = []

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                pass

            def incr(self, key):
                self._ops.append(("incr", key))

            def expire(self, key, ttl):
                self._ops.append(("expire", key, ttl))

            async def execute(self):
                results = []
                for op in self._ops:
                    if op[0] == "incr":
                        store[op[1]] = store.get(op[1], 0) + 1
                        results.append(store[op[1]])
                    elif op[0] == "expire":
                        ttls[op[1]] = op[2]
                        results.append(True)
                return results

        class FakeRedis:
            async def ping(self):
                return True

            def pipeline(self, transaction=True):
                return FakePipeline()

            async def aclose(self):
                pass

        import app.core.rate_limit as rl

        fake = FakeRedis()
        monkeypatch.setattr(rl, "_redis", fake)
        return fake

    @pytest.mark.asyncio
    async def test_allows_under_limit(self, _fake_redis):
        from app.core.rate_limit import check_rate_limit

        # 5 calls with limit=5 should all pass
        for _ in range(5):
            await check_rate_limit("user-1", limit=5, window_seconds=60)

    @pytest.mark.asyncio
    async def test_blocks_over_limit(self, _fake_redis):
        from fastapi import HTTPException
        from app.core.rate_limit import check_rate_limit

        limit = 3
        for _ in range(limit):
            await check_rate_limit("user-2", limit=limit, window_seconds=60)

        # The (limit+1)th call must raise 429
        with pytest.raises(HTTPException) as exc_info:
            await check_rate_limit("user-2", limit=limit, window_seconds=60)
        assert exc_info.value.status_code == 429

    @pytest.mark.asyncio
    async def test_different_users_independent(self, _fake_redis):
        from app.core.rate_limit import check_rate_limit

        limit = 2
        for _ in range(limit):
            await check_rate_limit("user-A", limit=limit, window_seconds=60)
            await check_rate_limit("user-B", limit=limit, window_seconds=60)

        # Both are at the limit — only user-A's next call is tested
        from fastapi import HTTPException

        with pytest.raises(HTTPException):
            await check_rate_limit("user-A", limit=limit, window_seconds=60)

        # user-B should also be blocked independently
        with pytest.raises(HTTPException):
            await check_rate_limit("user-B", limit=limit, window_seconds=60)
