# entra-sdk-agent-id

[![PyPI version](https://img.shields.io/pypi/v/entra-sdk-agent-id)](https://pypi.org/project/entra-sdk-agent-id/)
[![Python](https://img.shields.io/pypi/pyversions/entra-sdk-agent-id)](https://pypi.org/project/entra-sdk-agent-id/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

[Microsoft Entra Agent ID](https://learn.microsoft.com/en-us/entra/workload-id/agent-id-overview) のトークン取得をネイティブ Python で実装したライブラリです。[`azure.core.credentials.TokenCredential`](https://learn.microsoft.com/en-us/python/api/azure-core/azure.core.credentials.tokencredential) と互換性があります。

> **[English version](README.md)**

## このライブラリが必要な理由

公式の Microsoft Entra SDK for Agent ID は **サイドカーコンテナ** (`mcr.microsoft.com/entra-sdk/auth-sidecar`) として提供されています。**Foundry Hosted Agent** のような単一コンテナ環境ではサイドカーの追加が困難です。

本ライブラリは同じ 3 つの OAuth フローを **in-process** で実装し、サイドカーへの依存を排除します。

## 対応フロー

| フロー              | トークンチェーン  | 結果トークン | ユースケース                                                    |
| ------------------- | ----------------- | ------------ | --------------------------------------------------------------- |
| **Autonomous App**  | MI → T1 → TR      | アプリ専用   | エージェントが自身の権限で動作                                  |
| **Autonomous User** | MI → T1 → T2 → TR | 委任         | エージェントが設定済みユーザーの権限で動作 (非対話)             |
| **Interactive OBO** | MI → T1 + Tc → TR | 委任         | エージェントがサインイン済みユーザーの権限で動作 (On-Behalf-Of) |

### トークン用語

| トークン | 名称                          | 説明                                                                                           |
| -------- | ----------------------------- | ---------------------------------------------------------------------------------------------- |
| **MI**   | Managed Identity トークン     | `underlying_credential` からスコープ `api://AzureADTokenExchange/.default` で取得              |
| **T1**   | Blueprint exchange token      | 中間トークン (`aud` = Blueprint)。`client_credentials` + `fmi_path` で取得                     |
| **T2**   | Agent Identity exchange token | 中間トークン (`aud` = Agent Identity)。Autonomous User フローでのみ使用                        |
| **Tc**   | ユーザークライアントトークン  | サインイン済みユーザーのアクセストークン (`aud` = Blueprint)。Interactive OBO フローでのみ使用 |
| **TR**   | リソースアクセストークン      | ターゲット API 用の最終トークン。本ライブラリが公開する**唯一の**トークン                      |

プロトコルの詳細仕様:

- [Autonomous App OAuth フロー](https://learn.microsoft.com/en-us/entra/agent-id/identity-platform/agent-autonomous-app-oauth-flow)
- [Autonomous Agent User OAuth フロー](https://learn.microsoft.com/en-us/entra/agent-id/identity-platform/agent-user-oauth-flow)
- [Interactive Agent OBO OAuth フロー](https://learn.microsoft.com/en-us/entra/agent-id/identity-platform/agent-on-behalf-of-oauth-flow)

## インストール

```bash
pip install entra-sdk-agent-id
```

## クイックスタート

```python
from azure.identity import DefaultAzureCredential
from entra_sdk_agent_id import AgentIdentityCredential
```

### Autonomous App フロー

```python
credential = AgentIdentityCredential(
    tenant_id="<tenant-id>",
    blueprint_client_id="<blueprint-client-id>",
    agent_identity_client_id="<agent-identity-client-id>",
    underlying_credential=DefaultAzureCredential(),
)

token = credential.get_token("api://my-resource-api/.default")
# token.token にアプリ専用アクセストークン (TR) が格納される
```

### Autonomous User フロー

```python
credential = AgentIdentityCredential(
    tenant_id="<tenant-id>",
    blueprint_client_id="<blueprint-client-id>",
    agent_identity_client_id="<agent-identity-client-id>",
    underlying_credential=DefaultAzureCredential(),
    agent_username="agent-user@contoso.com",
)

token = credential.get_token("api://my-resource-api/access_as_user")
# token.token にエージェントユーザーの委任アクセストークン (TR) が格納される
```

### Interactive OBO フロー

```python
credential = AgentIdentityCredential(
    tenant_id="<tenant-id>",
    blueprint_client_id="<blueprint-client-id>",
    agent_identity_client_id="<agent-identity-client-id>",
    underlying_credential=DefaultAzureCredential(),
    user_assertion="<user-access-token>",  # サインイン済みユーザーの Tc トークン
)

token = credential.get_token("api://my-resource-api/access_as_user")
# token.token にサインイン済みユーザーの委任アクセストークン (TR) が格納される
```

## フロー自動判定

コンストラクタのパラメータに基づき、フローが自動的に選択されます:

| パラメータ            | フロー          |
| --------------------- | --------------- |
| `user_assertion` あり | Interactive OBO |
| `agent_username` あり | Autonomous User |
| どちらもなし          | Autonomous App  |

`agent_username` と `user_assertion` は排他的です (同時指定不可)。

## セキュリティ設計

- **TR (最終リソーストークン) のみを公開** — 中間トークン (MI, T1, T2) は戻り値やインスタンス属性に含めない
- 中間トークンはローカル変数に保持し、使用後に削除
- `__repr__` / `__str__` でトークン値を表示しない
- ログ出力は JWT クレーム (`aud`, `iss`, `exp`) のみ — 生トークン文字列は出力しない
- 依存関係を最小化 (`azure-core`, `requests` のみ)

詳細は [SECURITY.md](entra_agent_id/SECURITY.md) を参照してください。

## API リファレンス

### `AgentIdentityCredential`

```python
class AgentIdentityCredential:
    def __init__(
        self,
        *,
        tenant_id: str,                          # Entra テナント ID (UUID)
        blueprint_client_id: str,                 # Blueprint アプリ (クライアント) ID
        agent_identity_client_id: str,            # Agent Identity クライアント ID
        underlying_credential: TokenCredential,   # 例: DefaultAzureCredential()
        agent_username: str | None = None,        # Autonomous User フロー用
        user_assertion: str | None = None,        # Interactive OBO フロー用
    ) -> None: ...

    def get_token(self, *scopes: str, **kwargs) -> AccessToken: ...
    def close(self) -> None: ...
```

### `TokenExchangeError`

Entra ID の `/token` エンドポイントがエラーを返した場合にスローされます。

```python
class TokenExchangeError(Exception):
    error: str               # 例: "invalid_grant"
    error_description: str
    error_codes: list[int]
    status_code: int
```

## 動作要件

- Python >= 3.10
- `azure-core >= 1.30.0`
- `requests >= 2.31.0`
- `azure-identity` (ピア依存 — 呼び出し元が `TokenCredential` を提供)

## 開発

```bash
# 開発用依存関係のインストール
pip install -e ".[dev]"

# テストの実行
pytest tests/ -v
```

## プロジェクト構成

```text
src/entra_agent_id/
├── __init__.py           # 公開 API エクスポート
├── _credential.py        # AgentIdentityCredential 実装
├── _token_exchange.py    # /token エンドポイントへの低レベル呼び出し
├── _cache.py             # スレッドセーフなトークンキャッシュ
├── _errors.py            # TokenExchangeError
├── py.typed              # PEP 561 マーカー
docs/
├── DESIGN.ja.md          # 設計ドキュメント
└── SECURITY.ja.md        # セキュリティ設計・脅威モデル
tests/
└── test_credential.py    # ユニットテスト
```

## 関連リンク

### Entra Agent ID ドキュメント

- [Microsoft Entra Agent ID 概要](https://learn.microsoft.com/en-us/entra/workload-id/agent-id-overview)
- [Autonomous App OAuth フロー](https://learn.microsoft.com/en-us/entra/agent-id/identity-platform/agent-autonomous-app-oauth-flow) — アプリ専用トークン取得プロトコル
- [Autonomous App — トークン取得](https://learn.microsoft.com/en-us/entra/agent-id/identity-platform/autonomous-agent-request-tokens) — 実装ガイド
- [Autonomous Agent User OAuth フロー](https://learn.microsoft.com/en-us/entra/agent-id/identity-platform/agent-user-oauth-flow) — Agent User impersonation プロトコル
- [Interactive Agent OBO OAuth フロー](https://learn.microsoft.com/en-us/entra/agent-id/identity-platform/agent-on-behalf-of-oauth-flow) — On-Behalf-Of プロトコル
- [Interactive Agent — ユーザートークン取得](https://learn.microsoft.com/en-us/entra/agent-id/identity-platform/interactive-agent-request-user-tokens) — OBO 実装ガイド
- [Interactive Agent — ユーザー認証](https://learn.microsoft.com/en-us/entra/agent-id/identity-platform/interactive-agent-authenticate-user) — ユーザー認証ガイド
- [Interactive Agent — ユーザー同意](https://learn.microsoft.com/en-us/entra/agent-id/identity-platform/interactive-agent-request-user-authorization) — 同意フローガイド

### SDK・ライブラリ

- [Entra SDK Auth Sidecar](https://mcr.microsoft.com/entra-sdk/auth-sidecar) — 公式サイドカーコンテナ
- [azure-identity](https://pypi.org/project/azure-identity/) — Azure Identity クライアントライブラリ (Python)

## ライセンス

[MIT](LICENSE)
