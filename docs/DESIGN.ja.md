# entra-agent-id — 設計ドキュメント

## 1. 目的

Entra Agent ID の 3 つの OAuth フローにおけるトークン取得ロジックを、
`azure.core.credentials.TokenCredential` 互換の Python ライブラリとして提供する。

Foundry Hosted Agent のような **単一コンテナ環境** で、
公式サイドカー SDK (`mcr.microsoft.com/entra-sdk/auth-sidecar`) なしに
in-process でトークン取得を完結させる。

## 2. 背景

### 公式 SDK の状況

| SDK                              | 形態                              | 言語                  |
| -------------------------------- | --------------------------------- | --------------------- |
| Microsoft Entra SDK for Agent ID | サイドカーコンテナ (ASP.NET Core) | 言語非依存 (HTTP API) |
| Python / TypeScript クライアント | サイドカーへの HTTP ラッパー      | Python, TypeScript    |
| **ネイティブ Python SDK**        | **存在しない**                    | —                     |

### なぜネイティブ Python ライブラリが必要か

1. Foundry Hosted Agent は単一コンテナモデル — サイドカー追加が困難
2. プロトコルは OAuth 2.0 標準拡張であり安定している
3. `azure-identity` の `TokenCredential` に準拠すれば Azure SDK と統合可能

## 3. 対応フロー

```
┌────────────────────────────────────────────────────────────┐
│  Flow                     Token Chain        Result Token  │
├────────────────────────────────────────────────────────────┤
│  Autonomous App           MI → T1 → TR       app-only      │
│  Autonomous User          MI → T1 → T2 → TR  delegated     │
│  Interactive OBO          MI → T1 + Tc → TR   delegated    │
└────────────────────────────────────────────────────────────┘
```

全フローで共通の最初のステップ:

1. `underlying_credential` (MI 等) で `api://AzureADTokenExchange/.default` トークンを取得
2. MI トークンを `client_assertion` として T1 (Blueprint exchange token) を取得

## 4. 公開 API

### AgentIdentityCredential

```python
from entra_agent_id import AgentIdentityCredential
from azure.identity import DefaultAzureCredential

# ── Autonomous App Flow ──
cred = AgentIdentityCredential(
    tenant_id="...",
    blueprint_client_id="...",
    agent_identity_client_id="...",
    underlying_credential=DefaultAzureCredential(),
)
token = cred.get_token("api://my-api/.default")

# ── Autonomous User Flow ──
cred = AgentIdentityCredential(
    tenant_id="...",
    blueprint_client_id="...",
    agent_identity_client_id="...",
    underlying_credential=DefaultAzureCredential(),
    agent_username="agent-user@contoso.com",
)
token = cred.get_token("api://my-api/access_as_user")

# ── Interactive OBO Flow ──
cred = AgentIdentityCredential(
    tenant_id="...",
    blueprint_client_id="...",
    agent_identity_client_id="...",
    underlying_credential=DefaultAzureCredential(),
    user_assertion="eyJ...",  # Tc token
)
token = cred.get_token("api://my-api/access_as_user")
```

### フロー自動判定

| パラメータ            | フロー          |
| --------------------- | --------------- |
| `user_assertion` あり | Interactive OBO |
| `agent_username` あり | Autonomous User |
| どちらもなし          | Autonomous App  |

### 戻り値

`azure.core.credentials.AccessToken(token=str, expires_on=int)` — TR のみ。
中間トークン (T1, T2) は外部に公開しない。

## 5. モジュール構成

```
src/entra_agent_id/
├── __init__.py              # 公開 API (AgentIdentityCredential)
├── _credential.py           # AgentIdentityCredential 実装
├── _token_exchange.py       # Entra ID /token エンドポイントとの通信
├── _cache.py                # TTL ベースのトークンキャッシュ
├── _errors.py               # 例外クラス
├── py.typed                 # PEP 561 マーカー
└── pyproject.toml           # パッケージ定義
docs/
├── DESIGN.ja.md             # 本ドキュメント
├── SECURITY.ja.md           # セキュリティ設計
tests/
└── test_credential.py       # ユニットテスト
```

## 6. 依存関係

| パッケージ       | 用途                                           | 必須 |
| ---------------- | ---------------------------------------------- | ---- |
| `azure-core`     | `TokenCredential`, `AccessToken` 型            | Yes  |
| `azure-identity` | `DefaultAzureCredential` 等 (呼び出し元が注入) | Peer |
| `requests`       | Entra ID /token への HTTP POST                 | Yes  |

`msal` は直接使用しない。プロトコルが Entra Agent ID 固有の拡張
(`fmi_path`, `user_fic` grant type) を含むため、
MSAL の `ConfidentialClientApplication` では対応できない。

## 7. トークンキャッシュ

- T1 / T2 / TR それぞれに TTL キャッシュを適用
- キャッシュキー: `(scope, flow_type)` のタプル
- TTL: トークンの `expires_on` から 5 分のバッファを引いた値
- スレッドセーフ: `threading.Lock` で保護
