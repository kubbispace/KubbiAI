# OIDC Authentication Guide

KubbiAI uses standard **OpenID Connect (OIDC)** with the Authorization Code flow and **PKCE (`S256`)** for both browser sign-in (`/kubbi/login`) and CLI login (`kubbi login`), paired with per-request **RS256 JWT signature verification** against your identity provider's JWKS.

---

## How Authentication Works

1. **Browser sign-in:** Visiting `/kubbi/app` redirects unauthenticated users to `/kubbi/login`, which sets an `HttpOnly` flow cookie with cryptographic `state`, `nonce`, and a PKCE code verifier and redirects to your IdP's authorization endpoint.
2. **Callback & token exchange:** Your IdP redirects back to `https://<gateway-host>/kubbi/callback`. KubbiAI validates `state`, exchanges the authorization code at `KUBBI_GATEWAY_TOKEN_URL`, verifies the `RS256` JWT signature, `exp`, `iat`, `iss`, `aud`, and `nonce`, and stores the tokens **Fernet-encrypted** in the gateway database.
3. **Session & CSRF protection:** Browsers receive an `HttpOnly`, `SameSite` session cookie. All state-changing requests enforce `Origin` validation.
4. **CLI sign-in:** `kubbi login` calls `POST /kubbi/auth/start` with a loopback redirect URI (`http://127.0.0.1:<port>/callback`), completes the same OIDC PKCE flow in the system browser, exchanges the one-time handoff code at `POST /kubbi/auth/exchange`, and stores the opaque CLI ticket in the native OS keyring.
5. **Per-request verification:** JWT signatures and expiration are verified on every request. JWKS public keys are cached with bounded refresh and rotation support (including repeated `kid` values); stale keys are never used to permit expired or invalid tokens.

---

## Required Redirect URIs

Register this callback URL in your OIDC client configuration:

```text
https://<your-gateway-host>/kubbi/callback
```

No loopback redirect URI needs to be registered on your IdP for the `kubbi` CLI — the gateway handles the browser OIDC callback on `/kubbi/callback` and performs a secure one-time PKCE handoff to the CLI's local listener.

---

## Environment Variables Reference

### Shared Token Verification (API & Gateway)

| Variable | Required | Description |
| --- | --- | --- |
| `KUBBI_AUTH_PROVIDER` | Yes | Must be `oidc` |
| `KUBBI_ISSUER` | Yes | Exact `iss` claim emitted by your IdP (watch trailing slashes!) |
| `KUBBI_AUDIENCE` | Yes | Expected `aud` claim in access tokens (e.g., `kubbiai`) |
| `KUBBI_SUBJECT_CLAIM` | No | Claim used as the canonical user ID: `sub` (default) or `oid` (recommended for Microsoft Entra ID) |
| `KUBBI_JWKS_URL` | One of URL/File | HTTPS URL to the IdP's JWKS JSON document |
| `KUBBI_JWKS_FILE` | One of URL/File | Path to a mounted `jwks.json` public-key file (mutually exclusive with `KUBBI_JWKS_URL`) |
| `KUBBI_CA_BUNDLE` | No | Path to custom PEM CA bundle if your IdP uses a private PKI |

### Gateway OIDC Client Settings

| Variable | Required | Description |
| --- | --- | --- |
| `KUBBI_GATEWAY_PUBLIC_URL` | Yes | Public HTTPS origin of the gateway (no trailing path, e.g., `https://kubbiai.example.com`) |
| `KUBBI_GATEWAY_OIDC_CLIENT_ID` | Yes | Registered OIDC client ID |
| `KUBBI_GATEWAY_OIDC_CLIENT_SECRET_FILE` | Confidential clients | Path to mounted file containing the client secret (omit for public PKCE clients) |
| `KUBBI_GATEWAY_AUTHORIZATION_URL` | Yes | IdP OIDC authorization endpoint |
| `KUBBI_GATEWAY_TOKEN_URL` | Yes | IdP OIDC token endpoint |
| `KUBBI_GATEWAY_SCOPES` | No | Space-separated scopes (default: `openid profile email`) |
| `KUBBI_GATEWAY_ENCRYPTION_KEY_FILE` | Yes | Path to mounted 32-byte URL-safe base64 Fernet key |
| `KUBBI_GATEWAY_PLATFORM_ADMINS` | Recommended | JSON list of subject IDs granted platform admin privileges (e.g., `["user-uuid-1"]`) |

---

## Provider Setup Guides

### Keycloak

1. Create a realm (e.g., `kubbiai`) and an OpenID Connect client `kubbiai-web`:
   - **Client authentication:** On (confidential) or Off (public with PKCE `S256` required).
   - **Standard flow:** Enabled.
   - **Valid redirect URIs:** `https://kubbiai.example.com/kubbi/callback`.
2. Add an **Audience** protocol mapper on the client so access tokens contain `aud: "kubbiai"` (or set `KUBBI_AUDIENCE` to the client/audience value emitted by Keycloak).
3. Configure KubbiAI:

```bash
KUBBI_AUTH_PROVIDER=oidc
KUBBI_ISSUER=https://keycloak.example.com/realms/kubbiai
KUBBI_AUDIENCE=kubbiai
KUBBI_SUBJECT_CLAIM=sub
KUBBI_JWKS_URL=https://keycloak.example.com/realms/kubbiai/protocol/openid-connect/certs

KUBBI_GATEWAY_PUBLIC_URL=https://kubbiai.example.com
KUBBI_GATEWAY_OIDC_CLIENT_ID=kubbiai-web
KUBBI_GATEWAY_OIDC_CLIENT_SECRET_FILE=/run/gateway/oidc-client-secret
KUBBI_GATEWAY_AUTHORIZATION_URL=https://keycloak.example.com/realms/kubbiai/protocol/openid-connect/auth
KUBBI_GATEWAY_TOKEN_URL=https://keycloak.example.com/realms/kubbiai/protocol/openid-connect/token
KUBBI_GATEWAY_SCOPES="openid profile email"
```

---

### Google Workspace

1. In **Google Cloud Console → APIs & Services → Credentials**, create an **OAuth 2.0 Client ID** (Application type: **Web application**).
2. Add `https://kubbiai.example.com/kubbi/callback` under **Authorized redirect URIs**.
3. Restrict the OAuth consent screen to **Internal** if you only want users within your Google Workspace organization.
4. Configure KubbiAI (note that Google issues OIDC tokens with your Client ID as `aud` and `https://accounts.google.com` as `iss`):

```bash
KUBBI_AUTH_PROVIDER=oidc
KUBBI_ISSUER=https://accounts.google.com
KUBBI_AUDIENCE=<google-client-id>.apps.googleusercontent.com
KUBBI_SUBJECT_CLAIM=sub
KUBBI_JWKS_URL=https://www.googleapis.com/oauth2/v3/certs

KUBBI_GATEWAY_PUBLIC_URL=https://kubbiai.example.com
KUBBI_GATEWAY_OIDC_CLIENT_ID=<google-client-id>.apps.googleusercontent.com
KUBBI_GATEWAY_OIDC_CLIENT_SECRET_FILE=/run/gateway/oidc-client-secret
KUBBI_GATEWAY_AUTHORIZATION_URL=https://accounts.google.com/o/oauth2/v2/auth
KUBBI_GATEWAY_TOKEN_URL=https://oauth2.googleapis.com/token
KUBBI_GATEWAY_SCOPES="openid profile email"
```

---

### Okta

1. In the Okta Admin Console, create an **OIDC - OpenID Connect → Web Application**.
2. Set **Sign-in redirect URIs** to `https://kubbiai.example.com/kubbi/callback` and enable **Authorization Code** grant.
3. Under **Security → API → Authorization Servers**, use `default` (or a dedicated custom authorization server) and note its **Issuer URI** and **Audience** (e.g., `api://kubbiai`).
4. Configure KubbiAI:

```bash
KUBBI_AUTH_PROVIDER=oidc
KUBBI_ISSUER=https://<your-org>.okta.com/oauth2/default
KUBBI_AUDIENCE=api://kubbiai
KUBBI_SUBJECT_CLAIM=sub
KUBBI_JWKS_URL=https://<your-org>.okta.com/oauth2/default/v1/keys

KUBBI_GATEWAY_PUBLIC_URL=https://kubbiai.example.com
KUBBI_GATEWAY_OIDC_CLIENT_ID=<okta-client-id>
KUBBI_GATEWAY_OIDC_CLIENT_SECRET_FILE=/run/gateway/oidc-client-secret
KUBBI_GATEWAY_AUTHORIZATION_URL=https://<your-org>.okta.com/oauth2/default/v1/authorize
KUBBI_GATEWAY_TOKEN_URL=https://<your-org>.okta.com/oauth2/default/v1/token
KUBBI_GATEWAY_SCOPES="openid profile email"
```

---

### Microsoft Entra ID

1. Register an application in **Microsoft Entra ID → App registrations**.
2. Under **Authentication**, add a **Web** platform redirect URI: `https://kubbiai.example.com/kubbi/callback`.
3. Under **Expose an API**, set an Application ID URI (e.g., `api://<client-id>`) and define a delegated scope (e.g., `access_as_user`).
4. Under **Manifest**, ensure `requestedAccessTokenVersion` is `2` so Entra issues v2.0 JWTs signed with RS256 and `iss: https://login.microsoftonline.com/<tenant-id>/v2.0`.
5. Use **`KUBBI_SUBJECT_CLAIM=oid`** consistently across the API, gateway, and Helm charts so user identities are stable tenant object IDs rather than pairwise `sub` values:

```bash
KUBBI_AUTH_PROVIDER=oidc
KUBBI_ISSUER=https://login.microsoftonline.com/<tenant-id>/v2.0
KUBBI_AUDIENCE=api://<client-id>
KUBBI_SUBJECT_CLAIM=oid
KUBBI_JWKS_URL=https://login.microsoftonline.com/<tenant-id>/discovery/v2.0/keys

KUBBI_GATEWAY_PUBLIC_URL=https://kubbiai.example.com
KUBBI_GATEWAY_OIDC_CLIENT_ID=<client-id>
KUBBI_GATEWAY_OIDC_CLIENT_SECRET_FILE=/run/gateway/oidc-client-secret
KUBBI_GATEWAY_AUTHORIZATION_URL=https://login.microsoftonline.com/<tenant-id>/oauth2/v2.0/authorize
KUBBI_GATEWAY_TOKEN_URL=https://login.microsoftonline.com/<tenant-id>/oauth2/v2.0/token
KUBBI_GATEWAY_SCOPES="openid profile email api://<client-id>/access_as_user"
```

---

### Auth0 & Dex Quick Reference

| Provider | `KUBBI_ISSUER` | `KUBBI_JWKS_URL` | `AUTHORIZATION_URL` / `TOKEN_URL` |
| --- | --- | --- | --- |
| **Auth0** | `https://<tenant>.<region>.auth0.com/` | `https://<tenant>.<region>.auth0.com/.well-known/jwks.json` | `/authorize` and `/oauth/token` (include your API Identifier as `KUBBI_AUDIENCE`) |
| **Dex** | `https://dex.example.com/dex` | `https://dex.example.com/dex/keys` | `/dex/auth` and `/dex/token` |

---

## Local Synthetic Demo Mode

For local evaluation without an external IdP, run `make demo`. KubbiAI starts a loopback-only synthetic OIDC provider (`kubbiai --demo demo-idp`) on `127.0.0.1:8090` with pre-seeded demo analysts and keys under `.local/`. Never use `--demo` outside loopback development.

---

## Troubleshooting

- **Signature / algorithm rejected:** KubbiAI requires `RS256` JWTs with a string `kid` matching a single RSA key in the configured JWKS. Ensure your IdP is not issuing opaque (non-JWT) access tokens or `HS256` tokens.
- **Issuer mismatch:** Match `KUBBI_ISSUER` character-for-character with the token's `iss` claim, including or omitting any trailing `/` (for example, Auth0 includes a trailing slash while Keycloak and Entra v2.0 do not).
- **Audience mismatch:** Inspect a decoded access token's `aud` claim and ensure `KUBBI_AUDIENCE` matches it exactly.
- **JWKS unreachable behind corporate proxy/PKI:** Mount your root CA in `KUBBI_CA_BUNDLE` or distribute public keys via a Kubernetes Secret mounted at `KUBBI_JWKS_FILE`.
