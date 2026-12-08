# KubbiAI — Architecture & Operational Flows

> Versão em Português (PT-BR): [`docs/flows.pt-BR.md`](flows.pt-BR.md) · Excalidraw PT-BR: [`kubbiai-flow.pt-BR.excalidraw.md`](diagrams/kubbiai-flow.pt-BR.excalidraw.md)

This guide maps KubbiAI's end-to-end architecture, governed Tool Gateway (including Remote MCP Servers and private cluster zone workers), AI-assisted product delivery pipeline, SOC/SecOps containment workflow, and zero-trust Kubernetes deployment topology.

## Editable Excalidraw Canvas

For an executive + operational whiteboard overview combining all five bands into a single structured canvas:

- **Obsidian Excalidraw:** [`docs/diagrams/kubbiai-flow.excalidraw.md`](diagrams/kubbiai-flow.excalidraw.md) — open directly in Obsidian with the Excalidraw plugin enabled.
- **Standard Excalidraw JSON:** [`docs/diagrams/kubbiai-flow.excalidraw`](diagrams/kubbiai-flow.excalidraw) — open directly at [excalidraw.com](https://excalidraw.com) or with the VS Code Excalidraw extension.

---

## 1. Platform End-to-End Architecture

Horizontal overview from clients and external triggers through OIDC authentication, the FastAPI modular monolith, PostgreSQL 19, and the AI/sandbox runtimes.

```mermaid
flowchart LR
    subgraph ENTRY["1A. Clients & Triggers"]
        SPA["<b>Web SPA</b><br/>/kubbi/app (EN / PT-BR)"]
        CLI["<b>Go CLI & Local Runner</b><br/>kubbi login / chat / runner"]
        TRIG["<b>External Triggers</b><br/>GitHub App · OCSF Alerts · Heartbeats"]
    end

    subgraph EDGE["1B. Edge, OIDC & Gateway"]
        ING["<b>HTTPS Ingress</b><br/>Traefik / Nginx + TLS + SSE"]
        GW["<b>KubbiAI Gateway</b><br/>Encrypted Sessions · CSRF/Origin<br/>Workspace Proxy"]
        OIDC["<b>Standard OIDC IdP</b><br/>Keycloak · Dex · Okta · Entra · Auth0<br/>Auth Code + PKCE + RS256 JWKS"]
    end

    subgraph CORE["1C. Modular Monolith & Storage"]
        API["<b>FastAPI Modular Monolith</b><br/>/kubbi/platform/api<br/>identity · work · integrations<br/>knowledge · automation · operations"]
        PG[("<b>PostgreSQL 19</b><br/>96 Tables · Outbox<br/>FTS + pgvector · Fernet Vault")]
        MGW["<b>Model Gateway</b><br/>BYO OpenAI-Compatible LLMs<br/>Policies · Budgets · Audit"]
    end

    subgraph RUNTIME["1D. AI Runtimes & Sandboxes"]
        PI["<b>Durable Agent Runtime</b><br/>agent-service (Node 26 + Pi)<br/>SSE Turns & Resumable PVC"]
        SKILLS["<b>User-Owned Skills</b><br/>14 Curated MIT · Guardrails<br/>Progressive read_skill"]
        RUNNER["<b>Isolated Code Runners</b><br/>K8s kubbiai-jobs / Warm Pool<br/>Deny-All Net · RO RootFS"]
        DASH["<b>Opaque-Origin Dashboards</b><br/>Sandboxed iframe · connect-src none<br/>90d Evidence Snapshots"]
    end

    SPA -->|HTTPS + PKCE| ING
    CLI -->|HTTPS + PKCE| ING
    TRIG -->|Webhooks / API| ING
    ING --> GW
    GW <-->|PKCE / JWKS| OIDC
    GW -->|Authenticated Proxy| API
    API <--> PG
    API --> MGW
    API <-->|SSE & Outbox| PI
    PI --> SKILLS
    PI --> RUNNER
    PI --> DASH

    classDef blue fill:#eff6ff,stroke:#1d4ed8,stroke-width:1.5px,color:#0f172a
    classDef indigo fill:#eef2ff,stroke:#3730a3,stroke-width:1.5px,color:#0f172a
    classDef green fill:#f0fdf4,stroke:#15803d,stroke-width:1.5px,color:#0f172a
    classDef amber fill:#fffbeb,stroke:#b45309,stroke-width:1.5px,color:#0f172a
    class SPA,CLI,TRIG blue
    class ING,OIDC,GW indigo
    class API,PG,MGW green
    class PI,SKILLS,RUNNER,DASH amber
```

---

## 2. Governed Tool Gateway, Remote MCP Servers & HITL Write Approval

Every operational tool call — whether YAML manifest, OpenAPI 3.x spec, Cloudflare WAF, or Remote MCP Server (Streamable HTTP) — passes through fair queuing, adaptive rate limiting, SSRF/credential controls, and a strict Read vs. Write approval boundary.

```mermaid
flowchart LR
    subgraph CALLERS["2A. Callers & Priority Lanes"]
        P1["<b>P1: Detections & Alerts</b><br/>Highest Priority Lane"]
        P2["<b>P2: Analysts & Live Chat</b><br/>Interactive Scoped Calls"]
        P3["<b>P3: Dashboard Refreshes</b><br/>Viewer-Scoped Reads"]
        P4["<b>P4: AI Agents & Heartbeats</b><br/>Anti-Starvation · READ-ONLY"]
    end

    subgraph GOV["2B. Tool Gateway Governance"]
        FQ["<b>Fair Queue</b><br/>2-Level Stride (Team & User)"]
        RL["<b>Rate Limits + AIMD / Gradient2</b><br/>Backoff on 429/503 + Retry-After"]
        SEC["<b>HTTPS / SSRF Guard</b><br/>Fernet Key (personal > team)<br/>Secret Redaction + 64 KB Cap"]
    end

    DEC{"<b>Action Mode?</b><br/>READ vs. WRITE"}

    subgraph READPATH["2C-1. READ Path"]
        READ["<b>Direct Execution</b><br/>GET/HEAD · YAML reads<br/>MCP readOnlyHint: true<br/>(Jittered Retries)"]
    end

    subgraph WRITEPATH["2C-2. WRITE Path (HITL)"]
        PEND["<b>pending_approval</b><br/>POST/PUT/DELETE · Cloudflare Block<br/>MCP without readOnlyHint: true"]
        HUMAN["<b>Explicit Human Decision</b><br/>Compare-and-Set Once · Requester-Scoped<br/>(Zero Model/MCP Self-Approval)"]
        IDEMP["<b>Idempotent Dispatch</b><br/>Stable Idempotency-Key"]
    end

    subgraph TARGETS["2D. Execution Targets"]
        DIRECT["<b>Central Direct HTTPS</b><br/>Remote MCP (Streamable HTTP)<br/>OpenAPI 3.x · Cloudflare WAF"]
        ZONE["<b>Outbound Zone Workers</b><br/>kubbiai tool-executor (zone-1..N)<br/>Custom CA · Hot Secret Rotation<br/>Elastic · CrowdStrike · PAN-OS · FortiGate"]
    end

    P1 --> FQ
    P2 --> FQ
    P3 --> FQ
    P4 --> FQ
    FQ --> RL --> SEC --> DEC

    DEC -->|READ| READ
    DEC -->|WRITE| PEND --> HUMAN -->|Approved| IDEMP

    READ --> DIRECT
    READ --> ZONE
    IDEMP --> DIRECT
    IDEMP --> ZONE

    classDef caller fill:#f8fafc,stroke:#7e22ce,stroke-width:1.5px,color:#0f172a
    classDef gov fill:#faf5ff,stroke:#6b21a8,stroke-width:1.5px,color:#0f172a
    classDef decision fill:#fef3c7,stroke:#d97706,stroke-width:2px,color:#92400e
    classDef read fill:#f0fdf4,stroke:#15803d,stroke-width:1.5px,color:#14532d
    classDef write fill:#fffbeb,stroke:#b45309,stroke-width:1.5px,color:#78350f
    classDef target fill:#eff6ff,stroke:#1d4ed8,stroke-width:1.5px,color:#0f172a
    classDef worker fill:#ecfdf5,stroke:#0f766e,stroke-width:1.5px,color:#064e3b

    class P1,P2,P3,P4 caller
    class FQ,RL,SEC gov
    class DEC decision
    class READ read
    class PEND,HUMAN,IDEMP write
    class DIRECT target
    class ZONE worker
```

---

## 3. AI-Assisted Product Delivery Pipeline

End-to-end engineering flow from a Product Owner writing requirements through AI refinement, developer review with AI recommendations, iterative card-level fixes, sandboxed execution, GitHub PR automation, and human validation.

```mermaid
flowchart LR
    S1["<b>1. PO Requirement</b><br/>Creates Work Item in Space<br/>Scope & Acceptance Criteria"]
    S2["<b>2. AI Spec & Plan</b><br/>Outbox triggers refinement<br/>Architecture, Tasks & Risks"]
    S3["<b>3. Dev AI Review</b><br/>Team reviews with AI advice<br/>Posts comments on the card"]
    S4["<b>4. AI Fixes Plan</b><br/>Addresses review comments<br/>Updates plan & edge cases"]
    S5["<b>5. Execute & PR</b><br/>Isolated sandbox code + tests<br/>GitHub App opens linked PR"]
    S6["<b>6. Quality & Dev</b><br/>CI Tests · SAST · Skills<br/>Dev deploy + evidence bundle"]
    S7["<b>7. Validation → Done</b><br/>Moves to In Validation<br/>Human team approval → Done"]

    S1 --> S2 --> S3 --> S4
    S4 -.->|More review comments| S3
    S4 -->|Plan aligned| S5 --> S6 --> S7

    classDef po fill:#eff6ff,stroke:#1d4ed8,stroke-width:1.5px,color:#0f172a
    classDef ai fill:#eef2ff,stroke:#4f46e5,stroke-width:1.5px,color:#0f172a
    classDef rev fill:#faf5ff,stroke:#7c3aed,stroke-width:1.5px,color:#0f172a
    classDef exec fill:#ecfeff,stroke:#0369a1,stroke-width:1.5px,color:#0f172a
    classDef done fill:#f0fdf4,stroke:#15803d,stroke-width:2px,color:#14532d

    class S1 po
    class S2,S4 ai
    class S3 rev
    class S5,S6 exec
    class S7 done
```

---

## 4. Security Operations (SOC / SecOps) Alert-to-Containment Flow

How OCSF security findings move from ingestion through skill-guided investigation, sandboxed analytics and opaque-origin dashboards, to human-approved containment actions (such as blocking an abusive IP on Cloudflare WAF).

```mermaid
flowchart LR
    A1["<b>1. Alert Intake (OCSF)</b><br/>SIEM / EDR findings enter<br/>SOC Work Queue with SLA"]
    A2["<b>2. AI Triage & Context</b><br/>Active SOC Skills + Knowledge<br/>FTS & pgvector correlation"]
    A3["<b>3. Live Read Queries</b><br/>Elastic · CrowdStrike (zone worker)<br/>Cloudflare · Remote MCP (read-only)"]
    A4["<b>4. Sandbox & Dashboard</b><br/>Isolated Python IOC analysis<br/>Opaque-origin HTML + 90d snapshot"]
    A5["<b>5. Containment Proposal</b><br/>Cloudflare WAF IP block / rollback<br/>Halts in pending_approval"]
    A6["<b>6. Human Approve & Audit</b><br/>SecOps explicit approval once<br/>Idempotent write + full audit trail"]

    A1 --> A2 --> A3 --> A4 --> A5 --> A6

    classDef intake fill:#ecfdf5,stroke:#0f766e,stroke-width:1.5px,color:#0f172a
    classDef query fill:#eff6ff,stroke:#0284c7,stroke-width:1.5px,color:#0f172a
    classDef gate fill:#fffbeb,stroke:#d97706,stroke-width:2px,color:#78350f
    classDef ok fill:#f0fdf4,stroke:#15803d,stroke-width:2px,color:#14532d

    class A1,A2 intake
    class A3,A4 query
    class A5 gate
    class A6 ok
```

---

## 5. Kubernetes Zero-Trust Deployment Topology

Vertical layered topology produced by `deploy/helm/kubbiai`, `deploy/helm/kubbiai-gateway`, and `make k8s-up` (local `k3d` cluster with PostgreSQL 19, Dex OIDC + TLS, Traefik Ingress, default-deny `NetworkPolicy`, and isolated `kubbiai-jobs` code runners).

```mermaid
flowchart TD
    USERS["<b>Browsers (/kubbi/app) & kubbi CLI</b>"]

    subgraph NS_MAIN["Namespace: kubbiai (Default-Deny NetworkPolicy · Non-Root · RO RootFS)"]
        ING["<b>Ingress (Traefik / Nginx)</b><br/>TLS + SSE Streaming"]
        GW["<b>kubbiai-gateway Pod</b><br/>gateway-migrate initContainer · Session PVC"]
        OIDC["<b>OIDC Identity Provider</b><br/>Dex (local k3d) / Keycloak / Okta / Entra<br/>RS256 JWKS + PKCE"]
        API["<b>kubbiai-api Pod</b><br/>FastAPI Monolith · migrate Hook Job"]
        PG[("<b>kubbiai-postgres-0</b><br/>PostgreSQL 19 StatefulSet + PVC")]
        PI["<b>kubbiai-pi Pod</b><br/>Node 26 Durable Agent Runtime + PVC"]
    end

    subgraph NS_JOBS["Namespace: kubbiai-jobs (Zero-Egress Deny-All)"]
        SANDBOX["<b>Isolated Code-Runner Pool</b><br/>Ephemeral Pods / agent-sandbox Warm Pool<br/>Python & Bash · Non-Root · RO RootFS"]
    end

    subgraph EXT_CLOUD["External Cloud / SaaS Egress"]
        CLOUD["<b>BYO LLMs · Remote MCP · Cloudflare WAF</b><br/>Direct HTTPS Egress"]
    end

    subgraph PRIV_ZONE["Private Cluster Zones (zone-1..N) — Zero Inbound Ports"]
        EXEC["<b>kubbiai-tool-executor Pod</b><br/>Outbound HTTPS Polling Only<br/>Custom CA + Hot Token Rotation"]
        PRIV["<b>Internal Enterprise Tools</b><br/>Elastic SIEM · CrowdStrike EDR<br/>Palo Alto PAN-OS · FortiGate"]
    end

    USERS -->|HTTPS| ING
    ING --> GW
    GW <-->|PKCE / JWKS| OIDC
    GW --> API
    API <--> PG
    API <--> PI
    API --> CLOUD
    PI --> SANDBOX
    API <-.->|Outbound HTTPS Poll| EXEC
    EXEC -->|Zone-Scoped Calls| PRIV

    classDef edge fill:#eef2ff,stroke:#3730a3,stroke-width:1.5px,color:#0f172a
    classDef core fill:#f0fdf4,stroke:#15803d,stroke-width:1.5px,color:#0f172a
    classDef runtime fill:#fffbeb,stroke:#b45309,stroke-width:1.5px,color:#0f172a
    classDef worker fill:#ecfdf5,stroke:#0f766e,stroke-width:1.5px,color:#0f172a
    classDef ext fill:#f8fafc,stroke:#475569,stroke-width:1.5px,color:#0f172a

    class USERS,ING,OIDC,GW edge
    class API,PG core
    class PI,SANDBOX runtime
    class EXEC,PRIV worker
    class CLOUD ext
```
