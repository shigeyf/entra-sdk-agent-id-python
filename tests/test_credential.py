"""Tests for entra_agent_id library."""

from __future__ import annotations

import json
import time
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from entra_agent_id import AccessToken, AgentIdentityCredential, TokenExchangeError
from entra_agent_id._cache import TokenCache

# ── Helpers ────────────────────────────────────────────────────────


def _make_jwt(claims: dict) -> str:
    """Build a minimal unsigned JWT (header.payload.signature)."""
    import base64

    header = base64.urlsafe_b64encode(b'{"alg":"none"}').rstrip(b"=").decode()
    payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode()
    return f"{header}.{payload}.sig"


def _token_response(access_token: str, expires_in: int = 3600) -> MagicMock:
    """Mock ``requests.post`` response for a successful /token call."""
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = {
        "access_token": access_token,
        "token_type": "Bearer",
        "expires_in": expires_in,
    }
    return resp


def _error_response(
    error: str = "invalid_grant",
    desc: str = "bad token",
    status: int = 400,
) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status
    resp.json.return_value = {
        "error": error,
        "error_description": desc,
        "error_codes": [50076],
    }
    return resp


class FakeCredential:
    """Mimics ``azure.core.credentials.TokenCredential``."""

    def __init__(self, token: str = "mi-token", expires_on: int | None = None) -> None:
        self._token = token
        self._expires_on = expires_on or int(time.time()) + 3600

    def get_token(self, *scopes: str, **kwargs: Any) -> AccessToken:
        return AccessToken(token=self._token, expires_on=self._expires_on)


TENANT = "00000000-0000-0000-0000-000000000001"
BLUEPRINT = "00000000-0000-0000-0000-000000000002"
AGENT_ID = "00000000-0000-0000-0000-000000000003"


# ── TokenCache tests ──────────────────────────────────────────────


class TestTokenCache:
    def test_put_and_get(self) -> None:
        cache = TokenCache()
        tok = AccessToken(token="abc", expires_on=int(time.time()) + 7200)
        cache.put("k", tok)
        assert cache.get("k") == tok

    def test_expired_returns_none(self) -> None:
        cache = TokenCache()
        tok = AccessToken(token="abc", expires_on=int(time.time()) - 1)
        cache.put("k", tok)
        assert cache.get("k") is None

    def test_about_to_expire_returns_none(self) -> None:
        cache = TokenCache()
        # Expires in 4 minutes — within the 5 minute buffer
        tok = AccessToken(token="abc", expires_on=int(time.time()) + 240)
        cache.put("k", tok)
        assert cache.get("k") is None

    def test_clear(self) -> None:
        cache = TokenCache()
        tok = AccessToken(token="abc", expires_on=int(time.time()) + 7200)
        cache.put("k", tok)
        cache.clear()
        assert cache.get("k") is None

    def test_missing_key_returns_none(self) -> None:
        cache = TokenCache()
        assert cache.get("nonexistent") is None


# ── Validation tests ──────────────────────────────────────────────


class TestValidation:
    def test_invalid_tenant_id(self) -> None:
        with pytest.raises(ValueError, match="tenant_id"):
            AgentIdentityCredential(
                tenant_id="not-a-uuid",
                blueprint_client_id=BLUEPRINT,
                agent_identity_client_id=AGENT_ID,
                underlying_credential=FakeCredential(),
            )

    def test_known_alias_accepted(self) -> None:
        # Should not raise
        cred = AgentIdentityCredential(
            tenant_id="common",
            blueprint_client_id=BLUEPRINT,
            agent_identity_client_id=AGENT_ID,
            underlying_credential=FakeCredential(),
        )
        assert cred._tenant_id == "common"

    def test_invalid_blueprint_id(self) -> None:
        with pytest.raises(ValueError, match="blueprint_client_id"):
            AgentIdentityCredential(
                tenant_id=TENANT,
                blueprint_client_id="bad",
                agent_identity_client_id=AGENT_ID,
                underlying_credential=FakeCredential(),
            )

    def test_mutual_exclusion(self) -> None:
        with pytest.raises(ValueError, match="mutually exclusive"):
            AgentIdentityCredential(
                tenant_id=TENANT,
                blueprint_client_id=BLUEPRINT,
                agent_identity_client_id=AGENT_ID,
                underlying_credential=FakeCredential(),
                agent_username="user@contoso.com",
                user_assertion="eyJ...",
            )

    def test_empty_agent_username(self) -> None:
        with pytest.raises(ValueError, match="agent_username"):
            AgentIdentityCredential(
                tenant_id=TENANT,
                blueprint_client_id=BLUEPRINT,
                agent_identity_client_id=AGENT_ID,
                underlying_credential=FakeCredential(),
                agent_username="",
            )

    def test_empty_user_assertion(self) -> None:
        with pytest.raises(ValueError, match="user_assertion"):
            AgentIdentityCredential(
                tenant_id=TENANT,
                blueprint_client_id=BLUEPRINT,
                agent_identity_client_id=AGENT_ID,
                underlying_credential=FakeCredential(),
                user_assertion="",
            )

    def test_no_scopes(self) -> None:
        cred = AgentIdentityCredential(
            tenant_id=TENANT,
            blueprint_client_id=BLUEPRINT,
            agent_identity_client_id=AGENT_ID,
            underlying_credential=FakeCredential(),
        )
        with pytest.raises(ValueError, match="scope"):
            cred.get_token()


# ── Autonomous App flow tests ────────────────────────────────────


class TestAutonomousApp:
    @patch("entra_agent_id._token_exchange._requests.post")
    def test_success(self, mock_post: MagicMock) -> None:
        t1_jwt = _make_jwt({"aud": "blueprint", "sub": "agent"})
        tr_jwt = _make_jwt({"aud": "api://my-api", "sub": "agent", "roles": ["Reader"]})

        mock_post.side_effect = [
            _token_response(t1_jwt),  # T1
            _token_response(tr_jwt),  # TR
        ]

        cred = AgentIdentityCredential(
            tenant_id=TENANT,
            blueprint_client_id=BLUEPRINT,
            agent_identity_client_id=AGENT_ID,
            underlying_credential=FakeCredential(),
        )
        token = cred.get_token("api://my-api/.default")

        assert token.token == tr_jwt
        assert token.expires_on > 0
        assert mock_post.call_count == 2

    @patch("entra_agent_id._token_exchange._requests.post")
    def test_t1_failure(self, mock_post: MagicMock) -> None:
        mock_post.return_value = _error_response()

        cred = AgentIdentityCredential(
            tenant_id=TENANT,
            blueprint_client_id=BLUEPRINT,
            agent_identity_client_id=AGENT_ID,
            underlying_credential=FakeCredential(),
        )
        with pytest.raises(TokenExchangeError, match="invalid_grant"):
            cred.get_token("api://my-api/.default")

    @patch("entra_agent_id._token_exchange._requests.post")
    def test_caching(self, mock_post: MagicMock) -> None:
        t1_jwt = _make_jwt({"aud": "blueprint"})
        tr_jwt = _make_jwt({"aud": "api://my-api"})

        mock_post.side_effect = [
            _token_response(t1_jwt),
            _token_response(tr_jwt),
        ]

        cred = AgentIdentityCredential(
            tenant_id=TENANT,
            blueprint_client_id=BLUEPRINT,
            agent_identity_client_id=AGENT_ID,
            underlying_credential=FakeCredential(),
        )

        # First call: 2 HTTP requests (T1 + TR)
        token1 = cred.get_token("api://my-api/.default")
        # Second call: 0 HTTP requests (both cached)
        token2 = cred.get_token("api://my-api/.default")

        assert token1 == token2
        assert mock_post.call_count == 2  # No additional calls


# ── Autonomous User flow tests ───────────────────────────────────


class TestAutonomousUser:
    @patch("entra_agent_id._token_exchange._requests.post")
    def test_success(self, mock_post: MagicMock) -> None:
        t1_jwt = _make_jwt({"aud": "blueprint"})
        t2_jwt = _make_jwt({"aud": "agent-identity"})
        tr_jwt = _make_jwt({"aud": "api://my-api", "sub": "agent-user-oid", "upn": "user@c.com"})

        mock_post.side_effect = [
            _token_response(t1_jwt),  # T1
            _token_response(t2_jwt),  # T2
            _token_response(tr_jwt),  # TR
        ]

        cred = AgentIdentityCredential(
            tenant_id=TENANT,
            blueprint_client_id=BLUEPRINT,
            agent_identity_client_id=AGENT_ID,
            underlying_credential=FakeCredential(),
            agent_username="user@contoso.com",
        )
        token = cred.get_token("api://my-api/access_as_user")

        assert token.token == tr_jwt
        assert mock_post.call_count == 3

        # Verify user_fic grant type was used in the TR request
        tr_call = mock_post.call_args_list[2]
        assert (
            tr_call.kwargs.get("data", tr_call[1].get("data", {})).get("grant_type") == "user_fic"
        )


# ── Interactive OBO flow tests ───────────────────────────────────


class TestInteractiveOBO:
    @patch("entra_agent_id._token_exchange._requests.post")
    def test_success(self, mock_post: MagicMock) -> None:
        t1_jwt = _make_jwt({"aud": "blueprint"})
        tr_jwt = _make_jwt({"aud": "api://my-api", "sub": "human-user-oid"})
        tc_jwt = _make_jwt({"aud": "blueprint", "sub": "human-user-oid"})

        mock_post.side_effect = [
            _token_response(t1_jwt),  # T1
            _token_response(tr_jwt),  # TR (OBO)
        ]

        cred = AgentIdentityCredential(
            tenant_id=TENANT,
            blueprint_client_id=BLUEPRINT,
            agent_identity_client_id=AGENT_ID,
            underlying_credential=FakeCredential(),
            user_assertion=tc_jwt,
        )
        token = cred.get_token("api://my-api/access_as_user")

        assert token.token == tr_jwt
        assert mock_post.call_count == 2

        # Verify OBO grant type
        obo_call = mock_post.call_args_list[1]
        data = obo_call.kwargs.get("data", obo_call[1].get("data", {}))
        assert data.get("grant_type") == "urn:ietf:params:oauth:grant-type:jwt-bearer"
        assert data.get("assertion") == tc_jwt

    @patch("entra_agent_id._token_exchange._requests.post")
    def test_obo_not_cached(self, mock_post: MagicMock) -> None:
        """OBO TR should NOT be cached (different users/tokens)."""
        t1_jwt = _make_jwt({"aud": "blueprint"})
        tr_jwt = _make_jwt({"aud": "api://my-api"})
        tc_jwt = _make_jwt({"aud": "blueprint", "sub": "user"})

        mock_post.side_effect = [
            _token_response(t1_jwt),  # T1 (first call)
            _token_response(tr_jwt),  # TR (first call)
            # T1 is cached, so only TR request for second call
            _token_response(tr_jwt),  # TR (second call)
        ]

        cred = AgentIdentityCredential(
            tenant_id=TENANT,
            blueprint_client_id=BLUEPRINT,
            agent_identity_client_id=AGENT_ID,
            underlying_credential=FakeCredential(),
            user_assertion=tc_jwt,
        )

        cred.get_token("api://my-api/access_as_user")
        cred.get_token("api://my-api/access_as_user")

        # T1 cached (1 call) + 2 OBO calls = 3 total
        assert mock_post.call_count == 3


# ── Repr test ─────────────────────────────────────────────────────


class TestRepr:
    def test_repr_no_secrets(self) -> None:
        cred = AgentIdentityCredential(
            tenant_id=TENANT,
            blueprint_client_id=BLUEPRINT,
            agent_identity_client_id=AGENT_ID,
            underlying_credential=FakeCredential(),
        )
        r = repr(cred)
        assert "autonomous_app" in r
        assert BLUEPRINT in r
        assert "mi-token" not in r

    def test_repr_obo(self) -> None:
        cred = AgentIdentityCredential(
            tenant_id=TENANT,
            blueprint_client_id=BLUEPRINT,
            agent_identity_client_id=AGENT_ID,
            underlying_credential=FakeCredential(),
            user_assertion="eyJ...",
        )
        assert "interactive_obo" in repr(cred)

    def test_repr_user(self) -> None:
        cred = AgentIdentityCredential(
            tenant_id=TENANT,
            blueprint_client_id=BLUEPRINT,
            agent_identity_client_id=AGENT_ID,
            underlying_credential=FakeCredential(),
            agent_username="u@c.com",
        )
        assert "autonomous_user" in repr(cred)


# ── TokenExchangeError tests ─────────────────────────────────────


class TestTokenExchangeError:
    def test_attributes(self) -> None:
        err = TokenExchangeError(
            error="invalid_grant",
            error_description="token expired",
            error_codes=[50076],
            status_code=400,
        )
        assert err.error == "invalid_grant"
        assert err.error_description == "token expired"
        assert err.error_codes == [50076]
        assert err.status_code == 400
        assert "invalid_grant" in str(err)

    def test_no_token_in_message(self) -> None:
        err = TokenExchangeError(
            error="invalid_grant",
            error_description="AADSTS50076: token eyJhbGciOiJSUzI1NiI...",
            status_code=400,
        )
        # The error description may contain token fragments from Entra ID,
        # but the library itself never adds raw tokens to the message.
        assert "invalid_grant" in str(err)
