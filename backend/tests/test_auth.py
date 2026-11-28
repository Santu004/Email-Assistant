"""
Unit tests for Step 3 — Google Login & Token Lifecycle.

Covers:
  1. Login initiates PKCE flow and stores state + code_verifier
  2. OAuth state replay (and unknown state) returns 400
  3. Denied consent (?error=access_denied) redirects cleanly
  4. Unticked gmail.modify scope is rejected cleanly
  5. Callback stores Fernet-encrypted tokens (no plaintext), sets HttpOnly
     JWT session cookie, /auth/me returns user profile, /auth/logout clears cookie
  6. Re-login without refresh_token preserves existing encrypted_refresh_token
  7. get_credentials auto-refreshes expired access tokens and guards missing
     encrypted_refresh_token
  8. RefreshError marks needs_reauth=True and returns 401

Run from backend/:
    pytest tests/ -v
"""

import copy
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlparse

import pytest
from bson import ObjectId
from cryptography.fernet import Fernet
from fastapi import HTTPException
from google.auth.exceptions import RefreshError
from google.oauth2.credentials import Credentials
from httpx import ASGITransport, AsyncClient

_TEST_FERNET_KEY = Fernet.generate_key().decode()
_TEST_JWT_SECRET = "test-jwt-secret-at-least-32-chars-long!!"


class FakeOAuthStatesCollection:
    """In-memory stand-in for MongoDB `oauth_states` collection."""

    def __init__(self):
        self.docs: list[dict] = []

    async def insert_one(self, doc: dict):
        stored = copy.deepcopy(doc)
        stored.setdefault("_id", ObjectId())
        self.docs.append(stored)
        return MagicMock(inserted_id=stored["_id"])

    async def find_one_and_delete(self, filter_doc: dict):
        for idx, doc in enumerate(self.docs):
            if all(doc.get(k) == v for k, v in filter_doc.items()):
                return self.docs.pop(idx)
        return None


class FakeUsersCollection:
    """In-memory stand-in for MongoDB `users` collection."""

    def __init__(self):
        self.docs: list[dict] = []

    def _matches(self, doc: dict, filter_doc: dict) -> bool:
        return all(doc.get(k) == v for k, v in filter_doc.items())

    async def find_one(self, filter_doc: dict):
        for doc in self.docs:
            if self._matches(doc, filter_doc):
                return copy.deepcopy(doc)
        return None

    async def find_one_and_update(
        self,
        filter_doc: dict,
        update_doc: dict,
        upsert: bool = False,
        return_document=None,
    ):
        for doc in self.docs:
            if self._matches(doc, filter_doc):
                for key, val in update_doc.get("$set", {}).items():
                    doc[key] = val
                return copy.deepcopy(doc)

        if not upsert:
            return None

        new_doc = copy.deepcopy(filter_doc)
        new_doc["_id"] = ObjectId()
        for key, val in update_doc.get("$setOnInsert", {}).items():
            new_doc[key] = val
        for key, val in update_doc.get("$set", {}).items():
            new_doc[key] = val
        self.docs.append(new_doc)
        return copy.deepcopy(new_doc)

    async def update_one(self, filter_doc: dict, update_doc: dict):
        for doc in self.docs:
            if self._matches(doc, filter_doc):
                for key, val in update_doc.get("$set", {}).items():
                    doc[key] = val
                return MagicMock(matched_count=1, modified_count=1)
        return MagicMock(matched_count=0, modified_count=0)


class FakeFlow:
    """Minimal Flow mock exposing fetch_token() and credentials."""

    def __init__(self, creds: Credentials):
        self.credentials = creds
        self.fetched_codes: list[str | None] = []

    def fetch_token(self, **kwargs):
        self.fetched_codes.append(kwargs.get("code"))
        return {"access_token": self.credentials.token}


@pytest.fixture(autouse=True)
def _patch_settings():
    """Patch settings for every test so no real .env is needed."""
    from app.core.config import settings
    import app.core.security as sec

    with (
        patch.object(settings, "TOKEN_ENCRYPTION_KEY", _TEST_FERNET_KEY),
        patch.object(settings, "JWT_SECRET", _TEST_JWT_SECRET),
        patch.object(settings, "JWT_EXPIRY_HOURS", 1),
        patch.object(settings, "BACKEND_URL", "http://localhost:8000"),
        patch.object(settings, "FRONTEND_URL", "http://localhost:3000"),
        patch.object(settings, "GOOGLE_CLIENT_ID", "test-client-id"),
        patch.object(settings, "GOOGLE_CLIENT_SECRET", "test-client-secret"),
    ):
        sec._fernet = None
        yield
        sec._fernet = None


@pytest.fixture()
def fake_db(monkeypatch):
    """Provide isolated fake Mongo collections for users and oauth_states."""
    import app.auth.routes as routes
    import app.db.mongo as mongo
    import app.db.users as users_mod

    fake_users = FakeUsersCollection()
    fake_states = FakeOAuthStatesCollection()

    monkeypatch.setattr(mongo, "users_col", lambda: fake_users)
    monkeypatch.setattr(mongo, "oauth_states_col", lambda: fake_states)
    monkeypatch.setattr(users_mod, "users_col", lambda: fake_users)
    monkeypatch.setattr(routes, "oauth_states_col", lambda: fake_states)

    return fake_users, fake_states


def _make_creds(
    *,
    access_token: str = "ya29.plaintext-access-token",
    refresh_token: str | None = "1//plaintext-refresh-token",
    scopes: list[str] | None = None,
    expiry: datetime | None = None,
) -> Credentials:
    from app.auth.google_oauth import SCOPES

    return Credentials(
        token=access_token,
        refresh_token=refresh_token,
        token_uri="https://oauth2.googleapis.com/token",
        client_id="test-client-id",
        client_secret="test-client-secret",
        scopes=SCOPES if scopes is None else scopes,
        expiry=expiry
        or (datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=1)),
    )


class TestAuthRoutes:
    @pytest.mark.asyncio
    async def test_login_stores_pkce_state_and_redirects(self, fake_db):
        _, fake_states = fake_db
        from app.auth.google_oauth import SCOPES
        from app.main import app

        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://testserver",
            follow_redirects=False,
        ) as client:
            resp = await client.get("/auth/login")

        assert resp.status_code == 302
        location = resp.headers["location"]
        parsed = urlparse(location)
        params = parse_qs(parsed.query)

        assert location.startswith("https://accounts.google.com/o/oauth2/auth")
        assert params["access_type"] == ["offline"]
        assert params["prompt"] == ["consent"]
        assert params["redirect_uri"] == ["http://localhost:8000/auth/callback"]
        assert params["code_challenge_method"] == ["S256"]
        assert "code_challenge" in params
        assert "include_granted_scopes" not in params
        assert set(params["scope"][0].split()) == set(SCOPES)

        assert len(fake_states.docs) == 1
        state_doc = fake_states.docs[0]
        assert state_doc["state"] == params["state"][0]
        assert isinstance(state_doc["code_verifier"], str)
        assert len(state_doc["code_verifier"]) >= 43
        assert isinstance(state_doc["created_at"], datetime)

    @pytest.mark.asyncio
    async def test_oauth_state_replay_returns_400(self, fake_db, monkeypatch):
        _, fake_states = fake_db
        import app.auth.routes as routes
        from app.main import app

        await fake_states.insert_one(
            {
                "state": "one-time-state",
                "code_verifier": "verifier-123",
                "created_at": datetime.now(timezone.utc),
            }
        )

        monkeypatch.setattr(
            routes,
            "build_flow",
            lambda state=None, code_verifier=None: FakeFlow(_make_creds()),
        )
        monkeypatch.setattr(
            routes,
            "get_userinfo",
            lambda creds: {"email": "alice@example.com", "name": "Alice"},
        )

        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://testserver",
            follow_redirects=False,
        ) as client:
            first = await client.get(
                "/auth/callback",
                params={"code": "auth-code-1", "state": "one-time-state"},
            )
            replay = await client.get(
                "/auth/callback",
                params={"code": "auth-code-1", "state": "one-time-state"},
            )
            unknown = await client.get(
                "/auth/callback",
                params={"code": "auth-code-1", "state": "unknown-state"},
            )

        assert first.status_code == 302
        assert replay.status_code == 400
        assert unknown.status_code == 400

    @pytest.mark.asyncio
    async def test_denied_consent_redirects_cleanly(self, fake_db):
        fake_users, _ = fake_db
        from app.main import app

        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://testserver",
            follow_redirects=False,
        ) as client:
            resp = await client.get(
                "/auth/callback",
                params={"error": "access_denied"},
            )

        assert resp.status_code == 302
        assert (
            resp.headers["location"]
            == "http://localhost:3000/login?error=consent_denied"
        )
        assert "session" not in resp.cookies
        assert fake_users.docs == []

    @pytest.mark.asyncio
    async def test_unticked_gmail_modify_scope_rejected(
        self, fake_db, monkeypatch
    ):
        fake_users, fake_states = fake_db
        import app.auth.routes as routes
        from app.main import app

        await fake_states.insert_one(
            {
                "state": "scope-test-state",
                "code_verifier": "verifier-abc",
                "created_at": datetime.now(timezone.utc),
            }
        )

        partial_creds = _make_creds(
            scopes=[
                "openid",
                "https://www.googleapis.com/auth/userinfo.email",
                "https://www.googleapis.com/auth/userinfo.profile",
            ]
        )
        monkeypatch.setattr(
            routes,
            "build_flow",
            lambda state=None, code_verifier=None: FakeFlow(partial_creds),
        )
        monkeypatch.setattr(
            routes,
            "get_userinfo",
            lambda creds: {"email": "bob@example.com", "name": "Bob"},
        )

        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://testserver",
            follow_redirects=False,
        ) as client:
            resp = await client.get(
                "/auth/callback",
                params={"code": "auth-code-2", "state": "scope-test-state"},
            )

        assert resp.status_code == 302
        assert (
            resp.headers["location"]
            == "http://localhost:3000/login?error=missing_gmail_scope"
        )
        assert "session" not in resp.cookies
        assert fake_users.docs == []

    @pytest.mark.asyncio
    async def test_callback_encrypts_tokens_and_me_logout_flow(
        self, fake_db, monkeypatch
    ):
        fake_users, fake_states = fake_db
        import app.auth.routes as routes
        from app.core.security import decrypt_token
        from app.main import app

        plain_access = "ya29.super-secret-access-token"
        plain_refresh = "1//super-secret-refresh-token"
        captured_flow_args: dict = {}

        def _mock_build_flow(state=None, code_verifier=None):
            captured_flow_args["state"] = state
            captured_flow_args["code_verifier"] = code_verifier
            return FakeFlow(
                _make_creds(
                    access_token=plain_access,
                    refresh_token=plain_refresh,
                )
            )

        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://testserver",
            follow_redirects=False,
        ) as client:
            login_resp = await client.get("/auth/login")
            assert login_resp.status_code == 302
            state = fake_states.docs[0]["state"]
            expected_verifier = fake_states.docs[0]["code_verifier"]

            monkeypatch.setattr(routes, "build_flow", _mock_build_flow)
            monkeypatch.setattr(
                routes,
                "get_userinfo",
                lambda creds: {"email": "jane@example.com", "name": "Jane Doe"},
            )

            cb_resp = await client.get(
                "/auth/callback",
                params={"code": "google-code", "state": state},
            )

            assert cb_resp.status_code == 302
            assert cb_resp.headers["location"] == "http://localhost:3000/dashboard"
            assert captured_flow_args == {
                "state": state,
                "code_verifier": expected_verifier,
            }

            set_cookie = cb_resp.headers.get("set-cookie", "")
            assert "session=" in set_cookie
            assert "httponly" in set_cookie.lower()

            # Tokens in MongoDB must be encrypted bytes with no plaintext.
            assert len(fake_users.docs) == 1
            stored = fake_users.docs[0]
            assert isinstance(stored["encrypted_access_token"], bytes)
            assert isinstance(stored["encrypted_refresh_token"], bytes)
            assert plain_access.encode() not in stored["encrypted_access_token"]
            assert plain_refresh.encode() not in stored["encrypted_refresh_token"]
            assert decrypt_token(stored["encrypted_access_token"]) == plain_access
            assert decrypt_token(stored["encrypted_refresh_token"]) == plain_refresh
            assert stored["needs_reauth"] is False
            assert stored["token_expiry"] is not None

            # /auth/me works with the session cookie
            me_resp = await client.get("/auth/me")
            assert me_resp.status_code == 200
            assert me_resp.json() == {
                "email": "jane@example.com",
                "name": "Jane Doe",
                "needs_reauth": False,
            }

            # /auth/logout clears the session cookie
            logout_resp = await client.post("/auth/logout")
            assert logout_resp.status_code == 200
            assert logout_resp.json() == {"ok": True}

            # Subsequent /auth/me fails with 401
            after_logout_me = await client.get("/auth/me")
            assert after_logout_me.status_code == 401

    @pytest.mark.asyncio
    async def test_me_requires_valid_cookie(self, fake_db):
        from app.main import app

        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://testserver",
            follow_redirects=False,
        ) as client:
            no_cookie = await client.get("/auth/me")
            bad_cookie = await client.get(
                "/auth/me", cookies={"session": "not.a.valid.jwt"}
            )

        assert no_cookie.status_code == 401
        assert bad_cookie.status_code == 401


class TestUserAndCredentialLifecycle:
    @pytest.mark.asyncio
    async def test_upsert_never_overwrites_refresh_token_with_none(
        self, fake_db
    ):
        from app.core.security import decrypt_token, encrypt_token
        from app.db.users import upsert_user

        expiry = datetime.now(timezone.utc) + timedelta(hours=1)
        await upsert_user(
            email="keep@example.com",
            name="Keep User",
            access_enc=encrypt_token("access-1"),
            refresh_enc=encrypt_token("refresh-keep"),
            expiry=expiry,
        )
        updated = await upsert_user(
            email="keep@example.com",
            name="Keep User Updated",
            access_enc=encrypt_token("access-2"),
            refresh_enc=None,
            expiry=expiry,
        )

        assert decrypt_token(updated["encrypted_access_token"]) == "access-2"
        assert (
            decrypt_token(updated["encrypted_refresh_token"]) == "refresh-keep"
        )

    @pytest.mark.asyncio
    async def test_get_credentials_auto_refreshes_expired_token(
        self, fake_db, monkeypatch
    ):
        fake_users, _ = fake_db
        from app.auth.google_oauth import get_credentials
        from app.core.security import decrypt_token, encrypt_token
        from app.db.users import upsert_user

        expired_at = datetime.now(timezone.utc) - timedelta(minutes=15)
        user = await upsert_user(
            email="refresh@example.com",
            name="Refresh User",
            access_enc=encrypt_token("stale-access"),
            refresh_enc=encrypt_token("valid-refresh"),
            expiry=expired_at,
        )

        new_expiry = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(
            hours=1
        )

        def _fake_refresh(self, request):
            self.token = "fresh-access-token"
            self.expiry = new_expiry

        monkeypatch.setattr(Credentials, "refresh", _fake_refresh)

        creds = await get_credentials(user)
        assert creds.token == "fresh-access-token"

        stored = fake_users.docs[0]
        assert decrypt_token(stored["encrypted_access_token"]) == "fresh-access-token"
        assert stored["needs_reauth"] is False

    @pytest.mark.asyncio
    async def test_refresh_error_marks_needs_reauth_and_returns_401(
        self, fake_db, monkeypatch
    ):
        fake_users, _ = fake_db
        from app.auth.google_oauth import get_credentials
        from app.core.security import encrypt_token
        from app.db.users import upsert_user

        expired_at = datetime.now(timezone.utc) - timedelta(minutes=15)
        user = await upsert_user(
            email="revoked@example.com",
            name="Revoked User",
            access_enc=encrypt_token("stale-access"),
            refresh_enc=encrypt_token("revoked-refresh"),
            expiry=expired_at,
        )

        def _raise_refresh_error(self, request):
            raise RefreshError("invalid_grant: Token has been expired or revoked.")

        monkeypatch.setattr(Credentials, "refresh", _raise_refresh_error)

        with pytest.raises(HTTPException) as exc_info:
            await get_credentials(user)

        assert exc_info.value.status_code == 401
        assert exc_info.value.detail == "reconnect_google"
        assert fake_users.docs[0]["needs_reauth"] is True

    @pytest.mark.asyncio
    async def test_missing_refresh_token_guarded_safely(self, fake_db):
        fake_users, _ = fake_db
        from app.auth.google_oauth import get_credentials
        from app.core.security import encrypt_token
        from app.db.users import upsert_user

        # Unexpired access token with missing refresh_token returns Credentials safely
        valid_user = await upsert_user(
            email="norefresh@example.com",
            name="No Refresh",
            access_enc=encrypt_token("valid-access"),
            refresh_enc=None,
            expiry=datetime.now(timezone.utc) + timedelta(hours=1),
        )
        assert "encrypted_refresh_token" not in valid_user
        creds = await get_credentials(valid_user)
        assert creds.token == "valid-access"
        assert creds.refresh_token is None

        # Expired access token with missing refresh_token flags needs_reauth & raises 401
        expired_user = await upsert_user(
            email="norefresh-expired@example.com",
            name="No Refresh Expired",
            access_enc=encrypt_token("expired-access"),
            refresh_enc=None,
            expiry=datetime.now(timezone.utc) - timedelta(minutes=10),
        )
        with pytest.raises(HTTPException) as exc_info:
            await get_credentials(expired_user)

        assert exc_info.value.status_code == 401
        assert exc_info.value.detail == "reconnect_google"
        stored_expired = await fake_users.find_one({"_id": expired_user["_id"]})
        assert stored_expired["needs_reauth"] is True

    def test_get_userinfo_uses_oauth2_v2_discovery(self, monkeypatch):
        import app.auth.google_oauth as google_oauth

        mock_service = MagicMock()
        mock_service.userinfo.return_value.get.return_value.execute.return_value = {
            "email": "user@example.com",
            "name": "Test User",
        }
        mock_build = MagicMock(return_value=mock_service)
        monkeypatch.setattr(google_oauth, "build", mock_build)

        creds = _make_creds()
        info = google_oauth.get_userinfo(creds)

        mock_build.assert_called_once_with(
            "oauth2", "v2", credentials=creds, cache_discovery=False
        )
        assert info == {"email": "user@example.com", "name": "Test User"}
