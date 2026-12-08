# Access Control Policy

Rules governing identity, credentials, and human approval gates on KubbiAI.

## OIDC Authentication

Every browser session and CLI login authenticates through OIDC with PKCE and RS256 JWKS verification.

## Write Approvals

Mutating connector actions never execute automatically. Only the requesting user's interactive session can approve or reject them.

## Secret Rotation

Cluster zone executor tokens rotate without downtime via mounted Kubernetes Secrets.
