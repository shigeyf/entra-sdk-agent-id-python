"""entra-agent-id — TokenCredential for Entra Agent ID."""

from ._cache import AccessToken
from ._credential import AgentIdentityCredential
from ._errors import TokenExchangeError

__all__ = [
    "AccessToken",
    "AgentIdentityCredential",
    "TokenExchangeError",
]
