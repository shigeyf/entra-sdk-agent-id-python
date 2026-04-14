"""Custom exceptions for entra-agent-id."""

from __future__ import annotations


class TokenExchangeError(Exception):
    """Raised when an Entra ID token exchange request fails.

    Attributes:
        error: The OAuth error code (e.g. "invalid_grant").
        error_description: Human-readable description from Entra ID.
        error_codes: Entra ID numeric error codes for programmatic handling.
        status_code: HTTP status code from the /token response.
    """

    def __init__(
        self,
        *,
        error: str,
        error_description: str = "",
        error_codes: list[int] | None = None,
        status_code: int = 0,
    ) -> None:
        self.error = error
        self.error_description = error_description
        self.error_codes = error_codes or []
        self.status_code = status_code
        # Message intentionally excludes raw tokens.
        super().__init__(f"TokenExchangeError: {error} (HTTP {status_code}) — {error_description}")
