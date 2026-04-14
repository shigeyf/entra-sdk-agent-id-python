"""Low-level token exchange against the Entra ID /token endpoint.

All functions return ``AccessToken`` on success and raise
``TokenExchangeError`` on failure.  **No function logs or exposes raw
token strings.**
"""

from __future__ import annotations

import json
import logging
import time
from typing import TYPE_CHECKING

import requests as _requests

from ._cache import AccessToken
from ._errors import TokenExchangeError

if TYPE_CHECKING:
    pass

logger = logging.getLogger(__name__)

# ── Constants ──────────────────────────────────────────────────────
_TOKEN_EXCHANGE_SCOPE = "api://AzureADTokenExchange/.default"
_JWT_BEARER = "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
_OBO_GRANT = "urn:ietf:params:oauth:grant-type:jwt-bearer"
_USER_FIC_GRANT = "user_fic"
_TIMEOUT = 30


def _token_url(tenant_id: str) -> str:
    return f"https://login.microsoftonline.com/{tenant_id}/oauth2/v2.0/token"


def _parse_expires_on(body: dict) -> int:
    """Extract ``expires_on`` as epoch seconds."""
    if "expires_on" in body:
        return int(body["expires_on"])
    # Fallback: expires_in (seconds from now)
    return int(time.time()) + int(body.get("expires_in", 3600))


def _post_token(url: str, payload: dict) -> dict:
    """POST to the /token endpoint and return the JSON body.

    Raises ``TokenExchangeError`` on non-200 responses.
    """
    resp = _requests.post(url, data=payload, timeout=_TIMEOUT, allow_redirects=False)
    body: dict = resp.json()

    if resp.status_code == 200:
        return body

    raise TokenExchangeError(
        error=body.get("error", "unknown"),
        error_description=body.get("error_description", "N/A"),
        error_codes=body.get("error_codes", []),
        status_code=resp.status_code,
    )


# ── Step 1 (common): MI → T1 ──────────────────────────────────────


def acquire_t1(
    *,
    tenant_id: str,
    blueprint_client_id: str,
    agent_identity_client_id: str,
    mi_token: str,
) -> AccessToken:
    """Exchange an MI token for T1 (Blueprint exchange token).

    Args:
        tenant_id: Entra tenant ID.
        blueprint_client_id: Agent Identity Blueprint app (client) ID.
        agent_identity_client_id: Agent Identity client ID (``fmi_path``).
        mi_token: Token obtained from the underlying credential
                  for scope ``api://AzureADTokenExchange/.default``.

    Returns:
        ``AccessToken`` containing the T1 token.
    """
    payload = {
        "client_id": blueprint_client_id,
        "scope": _TOKEN_EXCHANGE_SCOPE,
        "grant_type": "client_credentials",
        "client_assertion_type": _JWT_BEARER,
        "client_assertion": mi_token,
        "fmi_path": agent_identity_client_id,
    }

    body = _post_token(_token_url(tenant_id), payload)
    logger.debug("T1 acquired (aud=%s)", _safe_claim(body.get("access_token", ""), "aud"))
    return AccessToken(token=body["access_token"], expires_on=_parse_expires_on(body))


# ── Autonomous App: T1 → TR ───────────────────────────────────────


def exchange_app_token(
    *,
    tenant_id: str,
    agent_identity_client_id: str,
    t1: str,
    scopes: str,
) -> AccessToken:
    """Exchange T1 for an app-only resource token (TR).

    Args:
        tenant_id: Entra tenant ID.
        agent_identity_client_id: Agent Identity client ID.
        t1: The T1 access token.
        scopes: Space-separated scopes (e.g. ``api://my-api/.default``).
    """
    payload = {
        "client_id": agent_identity_client_id,
        "scope": scopes,
        "grant_type": "client_credentials",
        "client_assertion_type": _JWT_BEARER,
        "client_assertion": t1,
    }

    body = _post_token(_token_url(tenant_id), payload)
    logger.debug("TR (app) acquired (aud=%s)", _safe_claim(body.get("access_token", ""), "aud"))
    return AccessToken(token=body["access_token"], expires_on=_parse_expires_on(body))


# ── Autonomous User: T1 → T2 ─────────────────────────────────────


def exchange_user_t2(
    *,
    tenant_id: str,
    agent_identity_client_id: str,
    t1: str,
) -> AccessToken:
    """Exchange T1 for T2 (Agent Identity exchange token).

    Args:
        tenant_id: Entra tenant ID.
        agent_identity_client_id: Agent Identity client ID.
        t1: The T1 access token.
    """
    payload = {
        "client_id": agent_identity_client_id,
        "scope": _TOKEN_EXCHANGE_SCOPE,
        "client_assertion_type": _JWT_BEARER,
        "client_assertion": t1,
        "grant_type": "client_credentials",
    }

    body = _post_token(_token_url(tenant_id), payload)
    logger.debug("T2 acquired (aud=%s)", _safe_claim(body.get("access_token", ""), "aud"))
    return AccessToken(token=body["access_token"], expires_on=_parse_expires_on(body))


# ── Autonomous User: T1 + T2 → TR ────────────────────────────────


def exchange_user_token(
    *,
    tenant_id: str,
    agent_identity_client_id: str,
    t1: str,
    t2: str,
    username: str,
    scopes: str,
) -> AccessToken:
    """Exchange T1 + T2 for a delegated resource token (TR) via ``user_fic``.

    Args:
        tenant_id: Entra tenant ID.
        agent_identity_client_id: Agent Identity client ID.
        t1: The T1 access token (client_assertion).
        t2: The T2 access token (user_federated_identity_credential).
        username: Agent User UPN.
        scopes: Space-separated scopes.
    """
    payload = {
        "client_id": agent_identity_client_id,
        "scope": scopes,
        "grant_type": _USER_FIC_GRANT,
        "client_assertion_type": _JWT_BEARER,
        "client_assertion": t1,
        "user_federated_identity_credential": t2,
        "username": username,
        "requested_token_use": "on_behalf_of",
    }

    body = _post_token(_token_url(tenant_id), payload)
    logger.debug("TR (user) acquired (aud=%s)", _safe_claim(body.get("access_token", ""), "aud"))
    return AccessToken(token=body["access_token"], expires_on=_parse_expires_on(body))


# ── Interactive OBO: T1 + Tc → TR ────────────────────────────────


def exchange_interactive_obo(
    *,
    tenant_id: str,
    agent_identity_client_id: str,
    t1: str,
    tc: str,
    scopes: str,
) -> AccessToken:
    """Exchange T1 + Tc for a delegated resource token (TR) via OBO.

    Args:
        tenant_id: Entra tenant ID.
        agent_identity_client_id: Agent Identity client ID.
        t1: The T1 access token (client_assertion).
        tc: The user's access token (aud = Blueprint).
        scopes: Space-separated scopes.
    """
    payload = {
        "client_id": agent_identity_client_id,
        "scope": scopes,
        "client_assertion_type": _JWT_BEARER,
        "client_assertion": t1,
        "grant_type": _OBO_GRANT,
        "assertion": tc,
        "requested_token_use": "on_behalf_of",
    }

    body = _post_token(_token_url(tenant_id), payload)
    logger.debug("TR (obo) acquired (aud=%s)", _safe_claim(body.get("access_token", ""), "aud"))
    return AccessToken(token=body["access_token"], expires_on=_parse_expires_on(body))


# ── Helpers ───────────────────────────────────────────────────────


def _safe_claim(token_str: str, claim: str) -> str:
    """Extract a single claim from a JWT for logging.  Never logs the full token."""
    import base64

    parts = token_str.split(".")
    if len(parts) < 2:
        return "?"
    try:
        payload = parts[1]
        payload += "=" * (-len(payload) % 4)
        decoded = base64.urlsafe_b64decode(payload)
        return str(json.loads(decoded).get(claim, "?"))
    except Exception:
        return "?"
