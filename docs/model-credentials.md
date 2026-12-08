# Model Credentials Without Keys

> **Status:** implemented on `feat/agent-workspaces-model-credentials` (December 2026): connections
> for Anthropic and OpenAI workload identity, team targets, Connect OpenRouter, the auth policy, key
> age, the Models page and Preferences › My model. Cloud identity (section 4) is not built yet.

KubbiAI already lets people bring their own model providers (Anthropic, OpenAI, Azure OpenAI,
OpenRouter, any OpenAI-compatible endpoint) at three scopes: **personal** (the person), **team** (the
tech lead) and **organization** (the platform admin), with a policy that decides which scopes serve each
area. Every provider is authenticated the same way: a static API key, encrypted with Fernet in the
database or mounted as a file, which the Model Gateway puts in the provider's header
(`integrations/adapters/model_forwarder.py`, `credential_headers`).

This proposal adds keyless authentication for organizations and teams, a one-click connection for
personal keys, and a place where people actually find all of it.

---

## 1. What providers allow

| Option | Status | Use in KubbiAI |
|---|---|---|
| Log in with a Claude.ai subscription (Pro/Max) | **Not allowed.** Anthropic does not permit third-party products to offer Claude.ai login or to route requests through subscription credentials ([legal and compliance](https://code.claude.com/docs/en/legal-and-compliance)). | Never offered. |
| OAuth with an Anthropic Console account | Not offered to third-party apps. `ant auth login` is for development on one's own machine ([authentication](https://platform.claude.com/docs/en/manage-claude/authentication)). | Not used. |
| Sign in with ChatGPT | Limited trial for selected partners, aimed at local apps, with preview API limits ([quickstart](https://developers.openai.com/siwc/quickstart)). Reusing the Codex CLI's login is not an offered path. | Not offered unless OpenAI admits KubbiAI to the program. |
| Workload Identity Federation (Anthropic, OpenAI) | Official. A workload's own JWT is exchanged for a short-lived API token ([Anthropic](https://platform.claude.com/docs/en/manage-claude/workload-identity-federation), [OpenAI](https://developers.openai.com/api/reference/workload-identity-federation)). Both document Kubernetes, including private clusters such as k3s. | **Organization and team providers, no stored secret.** |
| Cloud identity (Amazon Bedrock, Microsoft Foundry/Azure OpenAI, Google Cloud) | Official, keyless through the cloud's workload identity (IRSA or EKS Pod Identity, Entra workload identity, GKE Workload Identity or federation). | Organization and team providers on those clouds. |
| OpenRouter OAuth PKCE | Official. The user creates a key for the app, with their own spending limit and expiry ([OAuth](https://openrouter.ai/docs/guides/overview/auth/oauth)). | **"Connect OpenRouter" for personal providers.** |
| API keys | Official everywhere. | Kept for every scope; the policy can restrict them. |

## 2. Concepts

- **Connection** (organization, admin only): how KubbiAI proves who it is to a vendor. Kinds:
  `api_key` (today's behaviour), `anthropic_wif`, `openai_wif`, `aws`, `azure_entra`, `google`.
  A connection holds only non-secret identifiers for keyless kinds.
- **Provider** (organization, team or personal): a connection plus a **target** and a model catalog.
  The target is what keeps teams apart without separate secrets: an Anthropic workspace, an OpenAI
  project's service account, an AWS account and region, an Azure resource, a Google project.
- A team provider can reuse the organization's keyless connection with its own target, so a tech lead
  connects "the team's workspace" without ever handling a credential. Spend limits and rate limits then
  apply per workspace or project at the vendor, on top of KubbiAI's own budgets.
- Personal providers keep keys (pasted or created through OpenRouter's flow). Workload identity
  identifies KubbiAI, not the person, so it is not a personal option.

## 3. Workload Identity Federation

### 3.1 Anthropic

Exchange, from the Model Gateway, for each target:

```text
POST https://api.anthropic.com/v1/oauth/token
{ "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
  "assertion": "<fresh Kubernetes service account token>",
  "federation_rule_id": "fdrl_…", "organization_id": "<uuid>",
  "workspace_id": "wrkspc_…" }            # the provider's target
→ { "access_token": "sk-ant-oat01-…", "token_type": "Bearer", "expires_in": 3600, "scope": "…" }
```

- The token goes in `Authorization: Bearer`, not `x-api-key`; `anthropic-version` stays.
- One federation rule targets KubbiAI's service account and covers the workspaces of all teams
  (`workspace_id` is then required in each exchange). The service account must be a member of each
  workspace. The rule's scope should be `workspace:inference` (Messages, Models), not
  `workspace:developer`.
- Token lifetime comes from the rule (60 s to 24 h, default 1 h), capped at twice the remaining
  lifetime of the assertion.

### 3.2 OpenAI

```text
POST https://auth.openai.com/oauth/token
{ "grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
  "subject_token_type": "urn:ietf:params:oauth:token-type:jwt",
  "subject_token": "<fresh Kubernetes service account token>",
  "identity_provider_id": "…", "service_account_id": "…" }   # the provider's target
→ { "access_token": "…", "token_type": "Bearer", "expires_in": …, "expires_at": … }
```

- A mapping binds the cluster subject to one project's service account; each team's provider names its
  own `service_account_id`. Tokens last at most one hour, have no refresh token, and cannot call the
  Admin API. Whether one subject may map to several service accounts must be confirmed in the
  dashboard before relying on it.

### 3.3 The Kubernetes side

- **A projected token per vendor, never a Kubernetes API credential.** The gateway pod keeps
  `automountServiceAccountToken: false`. The Helm chart (`toolGateway.modelIdentity`) projects one
  service account token per enabled vendor, with that vendor's audience, under
  `/run/model-identity/<vendor>/token`, and runs the gateway as its own ServiceAccount
  (`<release>-gateway`, no Role bound). The kubelet rotates the file before it expires.
- **Single-use JWTs.** Anthropic treats each JWT `jti` as single-use by default. One exchange per
  connection and target per token lifetime fits that for a single target; when several teams' workspaces
  share one rule, turn the rule's `jti` check off (the token is audience-bound and short-lived). Minting
  a fresh token per exchange through the TokenRequest API was rejected: it would give the gateway a
  Kubernetes API credential.
- **Subject:** `system:serviceaccount:<namespace>:<gateway service account>`; the rule or mapping
  matches it exactly.
- **Issuer and keys:** the issuer comes from `/.well-known/openid-configuration`. Public clusters can
  use discovery at Anthropic; private clusters paste the key set (`/openid/v1/jwks`). The formats differ:
  Anthropic wants the `keys` array, OpenAI the whole document. KubbiAI shows both, ready to copy.
- **Key rotation:** the gateway stores a hash of the key set it showed the admin and alerts when the
  cluster's key set changes, because private-cluster registrations do not refresh themselves.

### 3.4 Token handling

- Tokens live only in the gateway's memory, per replica, keyed by connection and target; never in the
  database, logs, error responses or agent runtimes. Runtimes keep receiving KubbiAI's short opaque
  tickets, unchanged.
- Refresh at expiry minus 120 s, and again on demand at expiry minus 30 s (the SDKs' schedule), with
  one exchange in flight per key.
- A rejected exchange surfaces as `provider_auth_failed`. Exchanges fail with little detail (Anthropic
  always answers `Authentication failed`), so the screen points the admin to the vendor's
  authentication history, where Anthropic shows the precise reason (for example
  `match_subject_prefix` or `jti_reused`).

## 4. Cloud identity

| Cloud | Auth | Protocol notes |
|---|---|---|
| AWS | SigV4 signing from the default credential chain (IRSA or EKS Pod Identity) | Claude through Bedrock's Messages-API endpoint (Mantle) and Claude Platform on AWS; OpenAI models on Bedrock. Signing covers the body, so the forwarder signs each request instead of adding a header. |
| Azure | Microsoft Entra ID token from workload identity | Microsoft Foundry (Claude, required for some models) and Azure OpenAI; extends today's `azure_openai` kind, which only takes a key. |
| Google | Application Default Credentials (GKE Workload Identity, or workload identity federation from any cluster) | Claude on Google Cloud (Anthropic-managed or Vertex AI) and OpenAI models where offered. Vertex addressing puts the model in the URL, so the forwarder needs an adapter. |

These are the last phase (section 8): each needs a signing or addressing adapter in the forwarder,
and their exact scopes and endpoints are verified against the cloud's documentation when built.

## 5. Personal: Connect OpenRouter

1. "Connect OpenRouter" redirects to `https://openrouter.ai/auth` with KubbiAI's callback URL and an
   S256 code challenge, with a suggested spending limit, expiry and key label ("KubbiAI · <name>"); the
   person can change them there.
2. The callback exchanges the code (`POST /api/v1/auth/keys` with the verifier) for a key, stored
   encrypted as a personal provider exactly like a pasted key.
3. The person revokes it at OpenRouter at any time; a revoked key shows as disconnected on the next call.

Pasting a key stays available for every vendor.

## 6. Policy

The existing model policy (areas × scopes, allowed provider domains) gains one rule: **which connection
kinds each scope may use**. Examples an admin can set: organization and team providers keyless only;
personal providers keys and OpenRouter only. Static keys that remain show their age, with a rotation
reminder after a configurable period.

## 7. Screens

Today the providers are one panel among about ten on the Integrations page, and people miss them.
Labels and one-line hints in `en` and `pt-BR`, details in `InfoTip`, lists searchable and paginated:

- **Models** becomes its own page:
  - *Connections* (admin): add a connection; for workload identity a wizard shows the issuer URL, the
    subject, the audience and the key set in the vendor's format, each with a copy button, then asks
    for the identifiers created in the vendor's console and runs **Test** (an exchange plus a model
    list). Status per connection: healthy, last exchange error, key set changed.
  - *Providers*: organization and team providers with scope, connection, target and catalog. A tech
    lead adding a team provider picks "Use the organization's connection" and enters the team's
    workspace or service account, or pastes a key where the policy allows.
  - *Policy*: areas, domains and the allowed connection kinds per scope.
- **Preferences › My model**: personal providers, **Connect OpenRouter**, paste a key. The onboarding's
  "Use your own model" block stays and links here.
- Nothing on any screen suggests signing in with a Claude.ai or ChatGPT subscription.

## 8. Rollout

1. **Findability:** the Models page and Preferences › My model, without new auth kinds.
2. **Anthropic and OpenAI workload identity** for organization connections, team targets, the Test
   wizard and key-set drift alerts.
3. **Connect OpenRouter** for personal providers.
4. **Policy** on connection kinds per scope, and key age reminders.
5. **Cloud identity:** AWS, then Azure, then Google, each with its forwarder adapter.

## 9. API

Under `/kubbi/platform/api/models`, session-authenticated:

| Route | Who | What |
|---|---|---|
| `GET /identity` | admin | Issuer, subject, audience and key id of the pod's token per vendor |
| `GET /connections` | admin (full), tech lead (id, name, kind, status) | Connections with health: last token, last error, key set changed |
| `POST /connections`, `PATCH /connections/{id}`, `DELETE /connections/{id}` | admin | Manage; a connection in use cannot be deleted |
| `PUT /connections/{id}/keys` | admin | The cluster key set: stores its key ids, answers it in the vendor's format |
| `POST /connections/{id}/test` | admin | One exchange, optionally for a target |
| `POST /providers` with `connection_id` and `target` | tech lead (team), admin (organization) | A provider on a connection; never personal |
| `POST /openrouter/start`, `GET /openrouter/callback` | the person | OpenRouter's PKCE flow; lands on Preferences |
| `PUT /policy` with `auth_kinds`, `key_max_age_days` | admin | Fields left out keep their value |

## 10. Open questions

1. **Automating vendor setup.** Anthropic's Admin API can create federation issuers and rules (with an
   `org:admin` OAuth token) and workspaces; KubbiAI could offer "Create the team's workspace" instead of
   asking for an ID. OpenAI's pages describe mappings only in the dashboard.
2. **Budgets at the vendor.** Mirror KubbiAI team budgets as workspace or project spend limits, or keep
   budgets only in KubbiAI.
3. **Sign in with ChatGPT.** Apply to OpenAI's program for personal scope, or leave it out.
