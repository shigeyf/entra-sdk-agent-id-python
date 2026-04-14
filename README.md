# entra-sdk-agent-id

[![PyPI version](https://img.shields.io/pypi/v/entra-sdk-agent-id)](https://pypi.org/project/entra-sdk-agent-id/)
[![Python](https://img.shields.io/pypi/pyversions/entra-sdk-agent-id)](https://pypi.org/project/entra-sdk-agent-id/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

A native Python implementation of [Microsoft Entra Agent ID](https://learn.microsoft.com/en-us/entra/workload-id/agent-id-overview) token acquisition — compatible with [`azure.core.credentials.TokenCredential`](https://learn.microsoft.com/en-us/python/api/azure-core/azure.core.credentials.tokencredential).

## Why this library?

The official Microsoft Entra SDK for Agent ID ships as a **sidecar container** (`mcr.microsoft.com/entra-sdk/auth-sidecar`). Environments like **Foundry Hosted Agent** run a single-container model where adding a sidecar is impractical.

This library implements the same three OAuth flows **in-process**, with no sidecar dependency.

## Supported Flows

| Flow                | Token Chain       | Result Token | Use Case                                                        |
| ------------------- | ----------------- | ------------ | --------------------------------------------------------------- |
| **Autonomous App**  | MI → T1 → TR      | App-only     | Agent acts on its own behalf                                    |
| **Autonomous User** | MI → T1 → T2 → TR | Delegated    | Agent acts on behalf of a configured user (no user interaction) |
| **Interactive OBO** | MI → T1 + Tc → TR | Delegated    | Agent acts on behalf of a signed-in user (On-Behalf-Of)         |

### Token Glossary

| Token  | Name                          | Description                                                                                 |
| ------ | ----------------------------- | ------------------------------------------------------------------------------------------- |
| **MI** | Managed Identity token        | Obtained from the `underlying_credential` for scope `api://AzureADTokenExchange/.default`   |
| **T1** | Blueprint exchange token      | Intermediate token (`aud` = Blueprint). Acquired via `client_credentials` + `fmi_path`      |
| **T2** | Agent Identity exchange token | Intermediate token (`aud` = Agent Identity). Used only in Autonomous User flow              |
| **Tc** | User client token             | Access token from the signed-in user (`aud` = Blueprint). Used only in Interactive OBO flow |
| **TR** | Resource access token         | Final token for the target API. The **only** token exposed by this library                  |

For detailed protocol specifications, see:

- [Autonomous App OAuth flow](https://learn.microsoft.com/en-us/entra/agent-id/identity-platform/agent-autonomous-app-oauth-flow)
- [Autonomous Agent User OAuth flow](https://learn.microsoft.com/en-us/entra/agent-id/identity-platform/agent-user-oauth-flow)
- [Interactive Agent OBO OAuth flow](https://learn.microsoft.com/en-us/entra/agent-id/identity-platform/agent-on-behalf-of-oauth-flow)

## Installation

```bash
pip install entra-sdk-agent-id
```

## Quick Start

```python
from azure.identity import DefaultAzureCredential
from entra_sdk_agent_id import AgentIdentityCredential
```

### Autonomous App Flow

```python
credential = AgentIdentityCredential(
    tenant_id="<tenant-id>",
    blueprint_client_id="<blueprint-client-id>",
    agent_identity_client_id="<agent-identity-client-id>",
    underlying_credential=DefaultAzureCredential(),
)

token = credential.get_token("api://my-resource-api/.default")
# token.token contains the app-only access token (TR)
```

### Autonomous User Flow

```python
credential = AgentIdentityCredential(
    tenant_id="<tenant-id>",
    blueprint_client_id="<blueprint-client-id>",
    agent_identity_client_id="<agent-identity-client-id>",
    underlying_credential=DefaultAzureCredential(),
    agent_username="agent-user@contoso.com",
)

token = credential.get_token("api://my-resource-api/access_as_user")
# token.token contains a delegated access token (TR) for the agent user
```

### Interactive OBO Flow

```python
credential = AgentIdentityCredential(
    tenant_id="<tenant-id>",
    blueprint_client_id="<blueprint-client-id>",
    agent_identity_client_id="<agent-identity-client-id>",
    underlying_credential=DefaultAzureCredential(),
    user_assertion="<user-access-token>",  # Tc token from the signed-in user
)

token = credential.get_token("api://my-resource-api/access_as_user")
# token.token contains a delegated access token (TR) for the signed-in user
```

## Flow Auto-Detection

The flow is automatically selected based on the constructor parameters:

| Parameter                 | Flow            |
| ------------------------- | --------------- |
| `user_assertion` provided | Interactive OBO |
| `agent_username` provided | Autonomous User |
| Neither                   | Autonomous App  |

`agent_username` and `user_assertion` are mutually exclusive.

## Security Design

- **Only TR (final resource token) is exposed** — intermediate tokens (MI, T1, T2) are never returned or stored as instance attributes
- Intermediate tokens are held in local variables and deleted after use
- `__repr__` / `__str__` never expose token values
- Logging outputs only JWT claims (`aud`, `iss`, `exp`), never raw token strings
- Dependencies are minimized to `azure-core` and `requests`

See [SECURITY.md](entra_agent_id/SECURITY.md) for the full threat model.

## API Reference

### `AgentIdentityCredential`

```python
class AgentIdentityCredential:
    def __init__(
        self,
        *,
        tenant_id: str,                          # Entra tenant ID (UUID)
        blueprint_client_id: str,                 # Blueprint app (client) ID
        agent_identity_client_id: str,            # Agent Identity client ID
        underlying_credential: TokenCredential,   # e.g. DefaultAzureCredential()
        agent_username: str | None = None,        # For Autonomous User flow
        user_assertion: str | None = None,        # For Interactive OBO flow
    ) -> None: ...

    def get_token(self, *scopes: str, **kwargs) -> AccessToken: ...
    def close(self) -> None: ...
```

### `TokenExchangeError`

Raised when the Entra ID `/token` endpoint returns an error.

```python
class TokenExchangeError(Exception):
    error: str               # e.g. "invalid_grant"
    error_description: str
    error_codes: list[int]
    status_code: int
```

## Requirements

- Python >= 3.10
- `azure-core >= 1.30.0`
- `requests >= 2.31.0`
- `azure-identity` (peer dependency — caller provides a `TokenCredential`)

## Development

```bash
# Install dev dependencies
pip install -e ".[dev]"

# Run tests
pytest tests/ -v
```

## Project Structure

```text
src/entra_agent_id/
├── __init__.py           # Public API exports
├── _credential.py        # AgentIdentityCredential
├── _token_exchange.py    # Low-level /token endpoint calls
├── _cache.py             # Thread-safe token cache
├── _errors.py            # TokenExchangeError
├── py.typed              # PEP 561 marker
docs/
├── DESIGN.ja.md          # Design document
└── SECURITY.ja.md        # Security design & threat model
tests/
└── test_credential.py    # Unit tests
```

## Related

### Entra Agent ID Documentation

- [Microsoft Entra Agent ID Overview](https://learn.microsoft.com/en-us/entra/workload-id/agent-id-overview)
- [Autonomous App OAuth flow](https://learn.microsoft.com/en-us/entra/agent-id/identity-platform/agent-autonomous-app-oauth-flow) — App-only token acquisition protocol
- [Autonomous App — Request tokens](https://learn.microsoft.com/en-us/entra/agent-id/identity-platform/autonomous-agent-request-tokens) — Implementation guide
- [Autonomous Agent User OAuth flow](https://learn.microsoft.com/en-us/entra/agent-id/identity-platform/agent-user-oauth-flow) — Agent User impersonation protocol
- [Interactive Agent OBO OAuth flow](https://learn.microsoft.com/en-us/entra/agent-id/identity-platform/agent-on-behalf-of-oauth-flow) — On-Behalf-Of protocol
- [Interactive Agent — Request user tokens](https://learn.microsoft.com/en-us/entra/agent-id/identity-platform/interactive-agent-request-user-tokens) — OBO implementation guide
- [Interactive Agent — Authenticate user](https://learn.microsoft.com/en-us/entra/agent-id/identity-platform/interactive-agent-authenticate-user) — User authentication guide
- [Interactive Agent — Request user authorization](https://learn.microsoft.com/en-us/entra/agent-id/identity-platform/interactive-agent-request-user-authorization) — Consent flow guide

### SDK & Libraries

- [Entra SDK Auth Sidecar](https://mcr.microsoft.com/entra-sdk/auth-sidecar) — Official sidecar container
- [azure-identity](https://pypi.org/project/azure-identity/) — Azure Identity client library for Python

## License

[MIT](LICENSE)
