# KubbiAI — Arquitetura e Fluxos Operacionais (PT-BR)

> English version: [`docs/flows.md`](flows.md)

Este guia mapeia a arquitetura ponta a ponta do KubbiAI, o **Tool Gateway** governado (incluindo **Remote MCP Servers** e workers privados de zona), o pipeline de **Delivery com IA**, o fluxo de **SOC / SecOps** e a topologia **Kubernetes Zero-Trust**.

## Canvas Editável no Excalidraw

Visão executiva e operacional unificada em um único quadro estruturado em 5 faixas:

- **Obsidian Excalidraw (PT-BR):** [`docs/diagrams/kubbiai-flow.pt-BR.excalidraw.md`](diagrams/kubbiai-flow.pt-BR.excalidraw.md) — abra direto no Obsidian com o plugin Excalidraw ativo.
- **Excalidraw JSON padrão (PT-BR):** [`docs/diagrams/kubbiai-flow.pt-BR.excalidraw`](diagrams/kubbiai-flow.pt-BR.excalidraw) — abra em [excalidraw.com](https://excalidraw.com) ou na extensão Excalidraw do VS Code.

---

## 1. Arquitetura End-to-End da Plataforma

Visão horizontal da entrada (Web SPA, CLI Go e gatilhos externos) passando por autenticação OIDC, FastAPI Modular Monolith, PostgreSQL 19 e os runtimes de IA / sandboxes.

```mermaid
flowchart LR
    subgraph ENTRY["1A. Clientes e Gatilhos"]
        SPA["<b>Web SPA</b><br/>/kubbi/app (EN / PT-BR)"]
        CLI["<b>CLI Go e Runner Local</b><br/>kubbi login / chat / runner"]
        TRIG["<b>Gatilhos Externos</b><br/>GitHub App · Alertas OCSF · Heartbeats"]
    end

    subgraph EDGE["1B. Borda, OIDC e Gateway"]
        ING["<b>HTTPS Ingress</b><br/>Traefik / Nginx + TLS + SSE"]
        GW["<b>KubbiAI Gateway</b><br/>Sessões Criptografadas · CSRF/Origin<br/>Workspace Proxy"]
        OIDC["<b>Identity Provider OIDC</b><br/>Keycloak · Dex · Okta · Entra · Auth0<br/>Auth Code + PKCE + RS256 JWKS"]
    end

    subgraph CORE["1C. Modular Monolith e Dados"]
        API["<b>FastAPI Modular Monolith</b><br/>/kubbi/platform/api<br/>identity · work · integrations<br/>knowledge · automation · operations"]
        PG[("<b>PostgreSQL 19</b><br/>96 Tabelas · Outbox<br/>FTS + pgvector · Cofre Fernet")]
        MGW["<b>Model Gateway</b><br/>LLMs OpenAI-Compatible (BYO)<br/>Políticas · Budgets · Auditoria"]
    end

    subgraph RUNTIME["1D. Runtimes de IA e Sandboxes"]
        PI["<b>Durable Agent Runtime</b><br/>agent-service (Node 26 + Pi)<br/>Turnos SSE e PVC Retomável"]
        SKILLS["<b>Skills do Usuário</b><br/>14 Curadas MIT · Guardrails<br/>read_skill Progressivo"]
        RUNNER["<b>Code Runners Isolados</b><br/>K8s kubbiai-jobs / Warm Pool<br/>Rede Deny-All · RO RootFS"]
        DASH["<b>HTML Dashboards Opaque-Origin</b><br/>Iframe Sandbox · connect-src none<br/>Snapshots de Evidência 90d"]
    end

    SPA -->|HTTPS + PKCE| ING
    CLI -->|HTTPS + PKCE| ING
    TRIG -->|Webhooks / API| ING
    ING --> GW
    GW <-->|PKCE / JWKS| OIDC
    GW -->|Proxy Autenticado| API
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

## 2. Tool Gateway Governado, Remote MCP Servers e Aprovação Humana (HITL)

Toda chamada de ferramenta — manifest YAML, spec OpenAPI 3.x, Cloudflare WAF ou **Remote MCP Server** (Streamable HTTP) — passa por fila justa, rate limit adaptativo, validação SSRF/credenciais e barreira rígida de **READ vs. WRITE**.

```mermaid
flowchart LR
    subgraph CALLERS["2A. Origens e Prioridades"]
        P1["<b>P1: Detecções e Alertas</b><br/>Prioridade Máxima"]
        P2["<b>P2: Analistas e Chat</b><br/>Chamadas Interativas"]
        P3["<b>P3: Refresh de Dashboards</b><br/>Leitura no Escopo do Viewer"]
        P4["<b>P4: Agentes e Heartbeats</b><br/>Anti-Starvation · READ-ONLY"]
    end

    subgraph GOV["2B. Governança no Tool Gateway"]
        FQ["<b>Fair Queue</b><br/>Stride em 2 Níveis (Time e Usuário)"]
        RL["<b>Rate Limits + AIMD / Gradient2</b><br/>Backoff em 429/503 + Retry-After"]
        SEC["<b>Trava HTTPS / SSRF</b><br/>Chave Fernet (pessoal > time)<br/>Redaction + Teto de 64 KB"]
    end

    DEC{"<b>Tipo de Ação?</b><br/>READ vs. WRITE"}

    subgraph READPATH["2C-1. Fluxo READ"]
        READ["<b>Execução Direta</b><br/>GET/HEAD · Leituras YAML<br/>MCP readOnlyHint: true<br/>(Retries com Jitter)"]
    end

    subgraph WRITEPATH["2C-2. Fluxo WRITE (HITL)"]
        PEND["<b>pending_approval</b><br/>POST/PUT/DELETE · Bloqueio Cloudflare<br/>MCP sem readOnlyHint: true"]
        HUMAN["<b>Decisão Humana Explícita</b><br/>Compare-and-Set Único · Só Solicitante<br/>(Zero Auto-Aprovação por IA/MCP)"]
        IDEMP["<b>Disparo Idempotente</b><br/>Idempotency-Key Estável"]
    end

    subgraph TARGETS["2D. Destinos de Execução"]
        DIRECT["<b>HTTPS Direto Central</b><br/>Remote MCP (Streamable HTTP)<br/>OpenAPI 3.x · Cloudflare WAF"]
        ZONE["<b>Workers de Zona (Saída)</b><br/>kubbiai tool-executor (zone-1..N)<br/>Custom CA · Hot Secret Rotation<br/>Elastic · CrowdStrike · PAN-OS · FortiGate"]
    end

    P1 --> FQ
    P2 --> FQ
    P3 --> FQ
    P4 --> FQ
    FQ --> RL --> SEC --> DEC

    DEC -->|READ| READ
    DEC -->|WRITE| PEND --> HUMAN -->|Aprovado| IDEMP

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

## 3. Pipeline de Delivery Assistido por IA

Fluxo completo desde o PO escrevendo os requisitos, a IA montando o plano técnico, os devs do time analisando com recomendações da IA e comentando no card, a IA corrigindo os pontos até o card ir para **Em Validação** e receber aprovação humana.

```mermaid
flowchart LR
    S1["<b>1. Requisitos do PO</b><br/>Cria Work Item no Space<br/>Escopo e Critérios de Aceite"]
    S2["<b>2. Plano da IA</b><br/>Outbox dispara refinamento<br/>Arquitetura, Tarefas e Riscos"]
    S3["<b>3. Review dos Devs</b><br/>Time analisa c/ apoio da IA<br/>Comenta ajustes no card"]
    S4["<b>4. IA Corrige Pontos</b><br/>Endereça comentários do card<br/>Atualiza plano e edge cases"]
    S5["<b>5. Execução e PR</b><br/>Código + testes em sandbox<br/>GitHub App abre PR vinculado"]
    S6["<b>6. Quality & Dev</b><br/>Testes CI · SAST · Skills<br/>Deploy Dev + evidências"]
    S7["<b>7. Em Validação → Done</b><br/>Card vai para Em Validação<br/>Time valida e aprova → Done"]

    S1 --> S2 --> S3 --> S4
    S4 -.->|Novos comentários| S3
    S4 -->|Plano aprovado| S5 --> S6 --> S7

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

## 4. Operações de Segurança (SOC / SecOps) — Alerta até Contenção

Como alertas OCSF passam por triagem guiada por Skills, consultas read-only, análise em sandbox/dashboard e proposta de contenção (como bloqueio de IP no Cloudflare WAF) com aprovação humana obrigatória.

```mermaid
flowchart LR
    A1["<b>1. Entrada OCSF</b><br/>Alertas SIEM / EDR entram<br/>na fila SOC com SLA"]
    A2["<b>2. Triagem e Contexto</b><br/>Skills SOC + Knowledge<br/>FTS e busca pgvector"]
    A3["<b>3. Consultas Read-Only</b><br/>Elastic · CrowdStrike (worker)<br/>Cloudflare · Remote MCP"]
    A4["<b>4. Sandbox e Dashboard</b><br/>Análise Python isolada<br/>HTML Opaque-Origin + 90d"]
    A5["<b>5. Proposta de Contenção</b><br/>Bloqueio IP Cloudflare WAF<br/>Para em pending_approval"]
    A6["<b>6. Aprovação e Auditoria</b><br/>SecOps aprova 1 vez<br/>Write idempotente + log"]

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

## 5. Topologia Kubernetes Zero-Trust

Topologia vertical em camadas implantada por `deploy/helm/kubbiai`, `deploy/helm/kubbiai-gateway` e `make k8s-up` (cluster local `k3d` com PostgreSQL 19, Dex OIDC + TLS, Traefik Ingress, `NetworkPolicy` default-deny e runners isolados em `kubbiai-jobs`).

```mermaid
flowchart TD
    USERS["<b>Browsers (/kubbi/app) e kubbi CLI</b>"]

    subgraph NS_MAIN["Namespace: kubbiai (NetworkPolicy Default-Deny · Non-Root · RO RootFS)"]
        ING["<b>Ingress (Traefik / Nginx)</b><br/>TLS + Streaming SSE"]
        GW["<b>Pod kubbiai-gateway</b><br/>init gateway-migrate · PVC de Sessão"]
        OIDC["<b>Identity Provider OIDC</b><br/>Dex (k3d local) / Keycloak / Okta / Entra<br/>RS256 JWKS + PKCE"]
        API["<b>Pod kubbiai-api</b><br/>FastAPI Monolith · Job migrate"]
        PG[("<b>kubbiai-postgres-0</b><br/>PostgreSQL 19 StatefulSet + PVC")]
        PI["<b>Pod kubbiai-pi</b><br/>Node 26 Durable Agent Runtime + PVC"]
    end

    subgraph NS_JOBS["Namespace: kubbiai-jobs (Zero-Egress Deny-All)"]
        SANDBOX["<b>Pool de Code-Runners Isolados</b><br/>Pods Efêmeros / Warm Pool agent-sandbox<br/>Python & Bash · Non-Root · RO RootFS"]
    end

    subgraph EXT_CLOUD["Saída Externa Cloud / SaaS"]
        CLOUD["<b>LLMs BYO · Remote MCP · Cloudflare WAF</b><br/>Egress HTTPS Direto"]
    end

    subgraph PRIV_ZONE["Zonas Privadas (zone-1..N) — Zero Portas Inbound"]
        EXEC["<b>Pod kubbiai-tool-executor</b><br/>Polling HTTPS Somente Saída<br/>Custom CA + Hot Token Rotation"]
        PRIV["<b>Ferramentas Internas Privadas</b><br/>Elastic SIEM · CrowdStrike EDR<br/>Palo Alto PAN-OS · FortiGate"]
    end

    USERS -->|HTTPS| ING
    ING --> GW
    GW <-->|PKCE / JWKS| OIDC
    GW --> API
    API <--> PG
    API <--> PI
    API --> CLOUD
    PI --> SANDBOX
    API <-.->|Polling HTTPS Saída| EXEC
    EXEC -->|Chamadas da Zona| PRIV

    classDef edge fill:#eef2ff,stroke:#3730a3,stroke-width:1.5px,color:#0f172a
    classDef core fill:#f0fdf4,stroke:#15803d,stroke-width:1.5px,color:#0f172a
    classDef runtime fill:#fffbeb,stroke:#b45309,stroke-width:1.5px,color:#0f172a
    classDef worker fill:#ecfdf5,stroke:#0f766e,stroke-width:1.5px,color:#064e3b
    classDef ext fill:#f8fafc,stroke:#475569,stroke-width:1.5px,color:#0f172a

    class USERS,ING,OIDC,GW edge
    class API,PG core
    class PI,SANDBOX runtime
    class EXEC,PRIV worker
    class CLOUD ext
```
