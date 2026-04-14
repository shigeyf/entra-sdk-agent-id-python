"""AgentIdentityCredential — ``TokenCredential`` for Entra Agent ID.

Supports three OAuth flows:

* **Autonomous App**  — ``agent_username`` and ``user_assertion`` are both ``None``
* **Autonomous User** — ``agent_username`` is set
* **Interactive OBO** — ``user_assertion`` is set

See ``DESIGN.md`` for full specification.
"""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING, Any

from ._cache import AccessToken, TokenCache
from ._token_exchange import (
    acquire_t1,
    exchange_app_token,
    exchange_interactive_obo,
    exchange_user_t2,
    exchange_user_token,
)

if TYPE_CHECKING:
    from azure.core.credentials import TokenCredential

logger = logging.getLogger(__name__)

_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE
)
_KNOWN_TENANT_ALIASES = frozenset({"common", "organizations", "consumers"})
_TOKEN_EXCHANGE_SCOPE = "api://AzureADTokenExchange/.default"


def _validate_uuid(value: str, name: str) -> None:
    if not _UUID_RE.match(value):
        raise ValueError(f"{name} must be a valid UUID, got: {value!r}")


class AgentIdentityCredential:
    """``TokenCredential``-compatible credential for Entra Agent ID.

    Args:
        tenant_id: Microsoft Entra tenant ID (UUID or alias).
        blueprint_client_id: Agent Identity Blueprint application (client) ID.
        agent_identity_client_id: Agent Identity client ID.
        underlying_credential: A ``TokenCredential`` (e.g. ``DefaultAzureCredential``)
            used to obtain the initial MI token.
        agent_username: Agent User UPN for the Autonomous User flow.
            Mutually exclusive with ``user_assertion``.
        user_assertion: The user's Tc token for the Interactive OBO flow.
            Mutually exclusive with ``agent_username``.
    """

    def __init__(
        self,
        *,
        tenant_id: str,
        blueprint_client_id: str,
        agent_identity_client_id: str,
        underlying_credential: TokenCredential,
        agent_username: str | None = None,
        user_assertion: str | None = None,
    ) -> None:
        # ── Validation ──
        if tenant_id not in _KNOWN_TENANT_ALIASES:
            _validate_uuid(tenant_id, "tenant_id")
        _validate_uuid(blueprint_client_id, "blueprint_client_id")
        _validate_uuid(agent_identity_client_id, "agent_identity_client_id")

        if agent_username and user_assertion:
            raise ValueError("agent_username and user_assertion are mutually exclusive")
        if agent_username is not None and agent_username == "":
            raise ValueError("agent_username must not be empty when set")
        if user_assertion is not None and user_assertion == "":
            raise ValueError("user_assertion must not be empty when set")

        self._tenant_id = tenant_id
        self._blueprint_client_id = blueprint_client_id
        self._agent_identity_client_id = agent_identity_client_id
        self._underlying = underlying_credential
        self._agent_username = agent_username
        self._user_assertion = user_assertion

        # Caches (private, not exposed)
        self._t1_cache = TokenCache()
        self._t2_cache = TokenCache()
        self._tr_cache = TokenCache()

    # ── Public API ────────────────────────────────────────────────

    def get_token(
        self,
        *scopes: str,
        claims: str | None = None,
        tenant_id: str | None = None,
        **kwargs: Any,
    ) -> AccessToken:
        """Acquire an access token for the given scopes.

        Follows the ``azure.core.credentials.TokenCredential`` protocol.

        Returns:
            ``AccessToken(token=TR, expires_on=...)``
        """
        if not scopes:
            raise ValueError("At least one scope is required")

        scope_str = " ".join(scopes)

        if self._user_assertion is not None:
            return self._interactive_obo(scope_str)
        if self._agent_username is not None:
            return self._autonomous_user(scope_str)
        return self._autonomous_app(scope_str)

    def close(self) -> None:
        """Clear cached tokens."""
        self._t1_cache.clear()
        self._t2_cache.clear()
        self._tr_cache.clear()

    # ── Repr (no secrets) ────────────────────────────────────────

    def __repr__(self) -> str:
        flow = (
            "interactive_obo"
            if self._user_assertion
            else ("autonomous_user" if self._agent_username else "autonomous_app")
        )
        return (
            f"<AgentIdentityCredential flow={flow} "
            f"blueprint={self._blueprint_client_id} "
            f"agent={self._agent_identity_client_id}>"
        )

    # ── Private: flow implementations ────────────────────────────

    def _get_t1(self) -> str:
        """Acquire T1, using cache when possible.  Returns the raw T1 token string."""
        cached = self._t1_cache.get("t1")
        if cached is not None:
            return cached.token

        # Step 1: MI → MI token
        mi_access = self._underlying.get_token(_TOKEN_EXCHANGE_SCOPE)

        # Step 2: MI token → T1
        t1 = acquire_t1(
            tenant_id=self._tenant_id,
            blueprint_client_id=self._blueprint_client_id,
            agent_identity_client_id=self._agent_identity_client_id,
            mi_token=mi_access.token,
        )
        self._t1_cache.put("t1", t1)
        return t1.token

    def _autonomous_app(self, scopes: str) -> AccessToken:
        """Autonomous App flow: MI → T1 → TR (app-only)."""
        cache_key = f"app:{scopes}"
        cached = self._tr_cache.get(cache_key)
        if cached is not None:
            return cached

        t1 = self._get_t1()
        try:
            tr = exchange_app_token(
                tenant_id=self._tenant_id,
                agent_identity_client_id=self._agent_identity_client_id,
                t1=t1,
                scopes=scopes,
            )
        finally:
            del t1  # Minimize intermediate token lifetime

        self._tr_cache.put(cache_key, tr)
        return tr

    def _autonomous_user(self, scopes: str) -> AccessToken:
        """Autonomous User flow: MI → T1 → T2 → TR (delegated, Agent User)."""
        assert self._agent_username is not None
        cache_key = f"user:{self._agent_username}:{scopes}"
        cached = self._tr_cache.get(cache_key)
        if cached is not None:
            return cached

        t1 = self._get_t1()
        try:
            # T1 → T2
            t2_cached = self._t2_cache.get("t2")
            if t2_cached is not None:
                t2_str = t2_cached.token
            else:
                t2 = exchange_user_t2(
                    tenant_id=self._tenant_id,
                    agent_identity_client_id=self._agent_identity_client_id,
                    t1=t1,
                )
                self._t2_cache.put("t2", t2)
                t2_str = t2.token

            # T1 + T2 → TR
            tr = exchange_user_token(
                tenant_id=self._tenant_id,
                agent_identity_client_id=self._agent_identity_client_id,
                t1=t1,
                t2=t2_str,
                username=self._agent_username,
                scopes=scopes,
            )
        finally:
            del t1
            t2_str = ""  # noqa: F841 — overwrite local

        self._tr_cache.put(cache_key, tr)
        return tr

    def _interactive_obo(self, scopes: str) -> AccessToken:
        """Interactive OBO flow: MI → T1 + Tc → TR (delegated, human user).

        Note: TR is not cached for OBO because the Tc token may change
        between requests (different users or refreshed tokens).
        """
        assert self._user_assertion is not None

        t1 = self._get_t1()
        try:
            tr = exchange_interactive_obo(
                tenant_id=self._tenant_id,
                agent_identity_client_id=self._agent_identity_client_id,
                t1=t1,
                tc=self._user_assertion,
                scopes=scopes,
            )
        finally:
            del t1

        return tr
