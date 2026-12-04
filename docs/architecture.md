# Architecture: AI-Enabled Bank Application on Microservices

![Architecture diagram](diagrams/architecture.svg)

## 1. Context

Aurora Trust Bank (fictional) is replacing a monolith with microservices and adding a customer-facing AI Assistant. The prototype runs locally with **Docker Compose**. Azure is used for **Azure Blob Storage** (container `bank-policies`, the only document store).

> **Provider deviation (Azure OpenAI quota).** The brief requires Azure OpenAI as the only LLM provider. Our shared Azure subscription's Azure OpenAI quota was exhausted (many participants deploying at the same time), so no model deployment could be created. Chat therefore runs on **Groq's OpenAI-compatible API with `openai/gpt-oss-120b`**, and embeddings run **locally** with `BAAI/bge-small-en-v1.5` (fastembed/ONNX inside ai-assistant-service), because Groq has no embeddings API. **Azure Blob Storage is still the only document store.** The code keeps the Azure OpenAI client: `LLM_PROVIDER=azure` and `EMBEDDING_PROVIDER=azure` in `.env` switch back without code changes.

**Technology:**

- Python 3.12 / FastAPI for every service
- PostgreSQL 16, one instance per service
- RabbitMQ 3.13 (topic exchange `bank.events`)
- Qdrant 1.12 (vector DB)
- SQLite/JSONL audit store

## 2. Service catalogue and data ownership

| Service | Responsibility | Host port | Own data store | Synchronous dependencies (REST, timeout 5s) | Events |
|---|---|---|---|---|---|
| api-gateway | Single entry point, routing, JWT validation via auth-service (30s cache), rate limit (120/min per user/IP), aggregated `/health`, web UI | **8080** | none | all services | – |
| auth-service | Register, login, JWT (HS256, 60 min), roles CUSTOMER/ADMIN, seeded admin | – | `auth-db` (users) | – | publishes `user.login` |
| customer-service | Profile, KYC status (simulated auto-verify) | – | `customer-db` (customers) | – | – |
| account-service | Open account, balance, list; **sole owner of balances**; idempotent atomic balance operations | – | `account-db` (accounts, applied_operations) | customer-service (KYC) | – |
| transaction-service | Deposit, withdraw, idempotent transfer, statement; transactional outbox | – | `transaction-db` (operations, ledger_entries, outbox) | account-service | publishes `transfer.completed` |
| notification-service | Consumes events and records notifications (DB plus file log) | – | `notification-db` (notifications) and `/data/notifications.log` | – | consumes `transfer.completed`, `user.login` |
| document-service | Upload, list, fetch and delete policy documents (ADMIN) | – | **Azure Blob Storage** `bank-policies` | Azure Blob | – |
| ai-assistant-service | `/ai/chat`, RAG, prompts, tool calling, guardrails, audit, experiments | – | **Qdrant** `bank_policies` plus audit SQLite/JSONL (`ai-data` volume) | account- and transaction-service (with the user's JWT), Azure OpenAI, Azure Blob | – |

**No shared database.** Each service connects only to its own database container with its own credentials. If two services shared a database, schema changes would couple their deployments, one service could bypass the other's business rules (for example writing balances directly), and failures and load would spread across both. Cross-service data is obtained only through APIs or events.

## 3. Component diagram

```mermaid
flowchart LR
  Client[Client: Postman / Web UI] -->|HTTPS :8080| GW[api-gateway]
  GW -->|/auth/validate| AUTH[auth-service]
  GW --> CUS[customer-service]
  GW --> ACC[account-service]
  GW --> TXN[transaction-service]
  GW --> NOT[notification-service]
  GW --> DOC[document-service]
  GW --> AI[ai-assistant-service]
  AUTH --- ADB[(auth-db)]
  CUS --- CDB[(customer-db)]
  ACC --- ACDB[(account-db)]
  TXN --- TDB[(transaction-db)]
  NOT --- NDB[(notification-db)]
  ACC -->|internal: KYC| CUS
  TXN -->|internal: balance ops| ACC
  TXN -->|outbox relay: transfer.completed| MQ{{RabbitMQ bank.events}}
  AUTH -->|user.login| MQ
  MQ --> NOT
  DOC -->|upload/list| BLOB[(Azure Blob Storage bank-policies)]
  AI -->|read blobs| BLOB
  AI -->|vectors| QD[(Qdrant)]
  AI -->|chat completions| AOAI[Groq API: openai/gpt-oss-120b]
  AI -->|user JWT: accounts, statement| ACC
  AI -->|user JWT| TXN
  AI --- AUD[(Audit SQLite + JSONL)]
```

## 4. Transfer flow: idempotency, atomicity and events

```mermaid
sequenceDiagram
  autonumber
  participant C as Client
  participant G as api-gateway
  participant T as transaction-service
  participant A as account-service
  participant DB as transaction-db
  participant MQ as RabbitMQ
  participant N as notification-service
  C->>G: POST /transactions/transfer {requestId, from, to, amount} + JWT
  G->>G: validate JWT (auth-service, cached), rate limit, add X-Correlation-ID
  G->>T: forward
  T->>DB: INSERT operations(request_id PK, PENDING)
  alt requestId already COMPLETED
    T-->>C: 200 stored result, idempotent_replay=true (no second debit)
  end
  T->>A: GET /internal/accounts/{from} (ownership check → 403 if not caller's)
  T->>A: POST /internal/balance-operations {operation_id=requestId, TRANSFER}
  A->>A: one DB txn: lock both rows (ordered), check funds, debit+credit, record operation_id
  A-->>T: balances after (or 422 INSUFFICIENT_FUNDS)
  T->>DB: one DB txn: 2 ledger rows + status COMPLETED + outbox event
  T-->>C: 201 transfer result (does NOT wait for notification)
  loop every 2s (outbox relay)
    T->>MQ: publish transfer.completed (persistent, confirms)
  end
  MQ->>N: deliver (durable queue)
  N->>N: insert notifications (unique event_id+user_id), ack
```

**Idempotency.** It is enforced twice:

- `transaction-service` uses `request_id` as the primary key of `operations` and stores the response, so a replay returns it and a reuse with a different payload returns 409.
- `account-service` records `operation_id` in `applied_operations`, so a retry after a lost response cannot double-debit.

Transient upstream errors mark the operation `RETRYABLE`, so the same `requestId` can be retried safely.

**If notification-service is down,** transfers still succeed. Events wait in the durable queue and are processed on restart. If RabbitMQ is down, events wait in the outbox table. The consumer is idempotent.

## 5. AI chat flow

```mermaid
flowchart TD
  Q[POST /ai/chat + JWT] --> RL{per-user rate limit 10/min}
  RL -- exceeded --> E429[429 + audit]
  RL --> LEN{len ≤ MAX_INPUT_CHARS 2000?}
  LEN -- no --> E413[413 INPUT_TOO_LONG + audit]
  LEN --> PII[Mask PII: card, Aadhaar, phone, email, PAN]
  PII --> INJ{Prompt injection?}
  INJ -- yes --> BLK[blocked + log + audit]
  INJ --> ESC{Human requested?}
  ESC -- yes --> HUM[escalation + reference]
  ESC --> SCOPE{Action / other customer / advice / off-topic?}
  SCOPE -- yes --> REF[refusal]
  SCOPE --> INTENT{Intent}
  INTENT -- my transactions --> TOOLS[Chat with tools, tool_choice=required]
  TOOLS --> EXEC[ToolExecutor: validate args, ownership check, call services with user JWT]
  EXEC --> TOOLS
  TOOLS --> TXA[Plain-language explanation]
  INTENT -- policy question --> EMB[Embed masked question]
  EMB --> RET[Qdrant top-k + threshold + token budget]
  RET -- nothing passes --> NF[not_found, NO model call]
  RET --> GEN[rag_answer/v2 → JSON]
  GEN --> VAL{Valid JSON? cited IDs retrieved? answer_found?}
  VAL -- no --> NF
  VAL --> ANS[Answer + citations doc/page; escalate if confidence < 0.5]
  TXA --> OUT[Output: mask PII, disclaimer]
  ANS --> OUT
  NF --> OUT
  REF --> OUT
  BLK --> OUT
  HUM --> OUT
  OUT --> AUD[(Audit: tokens, cost, sources, guardrail outcome, prompt version)]
```

## 6. Ingestion flow

```mermaid
flowchart LR
  ADM[ADMIN] -->|POST /documents| DS[document-service] --> BL[(Blob bank-policies)]
  ADM -->|POST /ai/ingest| AI[ai-assistant-service]
  AI -->|list + download| BL
  AI --> CMP{etag vs indexed etag}
  CMP -- unchanged --> SKIP[skip]
  CMP -- new/changed --> EX[extract pages PDF/DOCX/TXT] --> CH[token chunks 600/80 per page] --> EM[local embeddings bge-small-en-v1.5] --> DEL[delete old chunks of doc] --> UP[(Qdrant upsert, uuid5 IDs + metadata)]
  CMP -- blob deleted --> PURGE[delete doc chunks]
```

## 7. Cross-cutting concerns

**Security**

- JWT is validated at the gateway (through auth-service `/auth/validate`) **and** again in each service (`common.get_current_user`, shared `JWT_SECRET`): defence in depth.
- Role checks: ADMIN for documents, ingestion and audit.
- `/internal/*` endpoints are never routed by the gateway and require `X-Internal-Key` (`INTERNAL_SERVICE_TOKEN`).
- Only the gateway application port (8080) is published. The Qdrant (6333) and RabbitMQ (15672) consoles are exposed for evidence only.
- Containers run as a non-root user. Secrets come only from `.env`, which is git-ignored.

**Correlation IDs.** The ASGI middleware (`common.CorrelationIdMiddleware`) accepts or creates `X-Correlation-ID`, stores it in a context variable included in every JSON log line, echoes it in the response, and propagates it on outbound REST calls and in RabbitMQ message headers. The notification consumer logs it, and the AI audit stores it. One ID therefore traces a request across gateway → transaction → account → RabbitMQ → notification.

**Error format** (all services):

```json
{"error": {"status": 422, "code": "INSUFFICIENT_FUNDS", "message": "Insufficient funds: available balance is 500.00 INR, requested 900 INR",
           "details": null, "service": "account-service", "correlation_id": "6f1c…", "timestamp": "2026-12-04T10:15:02Z"}}
```

**Resilience**

- REST timeouts of 5s between services and 10s/120s at the gateway (the longer one for AI); upstream errors map to 503/504.
- LLM calls (Groq, or Azure OpenAI) retry with exponential back-off.
- Transactional outbox and a durable queue with manual ack.
- DB startup retry.
- Compose health checks on every container, with `depends_on: condition: service_healthy` for startup order (databases/broker → core services → AI → gateway).
- `restart: unless-stopped`.

## 8. Moving to a managed Azure environment

| Concern | Local (now) | Managed Azure |
|---|---|---|
| Compute | Docker Compose | Azure Container Apps (simplest) or AKS. One app per service, built in CI to Azure Container Registry |
| Secrets | `.env` file | **Azure Key Vault** plus **managed identity** (Entra ID auth to Azure OpenAI and Blob, so no keys at all) |
| Databases | 5 Postgres containers | **Azure Database for PostgreSQL Flexible Server**, one database/server per service, private endpoints |
| Messaging | RabbitMQ | **Azure Service Bus** topics/subscriptions (or RabbitMQ on AKS) |
| Vector DB | Qdrant container | Qdrant on AKS, or **Azure AI Search** vector index |
| Gateway / rate limit | FastAPI gateway, in-memory limits | **Azure API Management** (JWT validation, per-user quotas) plus Front Door/WAF |
| Monitoring | JSON stdout logs | **Application Insights / OpenTelemetry** distributed tracing (correlation ID → trace ID), Log Analytics alerts, Azure OpenAI metrics dashboards |
| Scaling | Single replica | HPA / KEDA autoscaling on CPU, HTTP and queue length; the stateless services scale out (move the rate limiter and audit to Redis and a database) |
| Safety | Regex guardrails plus the default content filter | Azure AI Content Safety Prompt Shields, custom content-filter policy, groundedness detection |
