# AI-Enabled Bank Application on Microservices (LLM + Azure Blob Storage)

> **Provider deviation (Azure OpenAI quota).** The brief requires Azure OpenAI as the only LLM provider. Our shared Azure subscription's Azure OpenAI quota was exhausted (many participants deploying at the same time), so no model deployment could be created. Chat therefore runs on **Groq's OpenAI-compatible API with `openai/gpt-oss-120b`**, and embeddings run **locally** with `BAAI/bge-small-en-v1.5` (fastembed/ONNX inside ai-assistant-service), because Groq has no embeddings API. **Azure Blob Storage is still the only document store.** The code keeps the Azure OpenAI client: `LLM_PROVIDER=azure` and `EMBEDDING_PROVIDER=azure` in `.env` switch back without code changes.

EY AI Training, Assessment 2 (Capstone). This is a retail bank prototype built as **8 microservices**. Each service has its
own codebase, container and data store. It includes an **AI Assistant** that:

- answers policy and product questions with **RAG over documents stored in Azure Blob Storage**,
- explains the logged-in customer's own transactions using **function calling**,
- is protected by guardrails, an audit log and a per-user rate limit.

Everything runs locally with **one command**. Azure is used for Blob Storage (and for Azure OpenAI when quota is available).

![Architecture](docs/diagrams/architecture.png)

| Service | Responsibility | Data store |
|---|---|---|
| api-gateway | Single entry point (`:8080`), routing, JWT validation via auth-service, rate limiting, correlation IDs, web UI | none |
| auth-service | Register, login, JWT issue/validate, roles CUSTOMER / ADMIN | PostgreSQL `auth-db` |
| customer-service | Profile and KYC status | PostgreSQL `customer-db` |
| account-service | Open/list accounts, balances, atomic + idempotent balance operations | PostgreSQL `account-db` |
| transaction-service | Deposit, withdraw, idempotent transfer, statement, transactional outbox | PostgreSQL `transaction-db` |
| notification-service | Consumes `transfer.completed` / `user.login` events from RabbitMQ | PostgreSQL `notification-db` + file log |
| document-service | ADMIN upload/list/fetch/delete of policy documents | **Azure Blob Storage** (`bank-policies`) |
| ai-assistant-service | `/ai/chat`, RAG, prompt templates, tool calling, guardrails, audit; Groq chat + local embeddings | **Qdrant** vector DB + audit store (SQLite/JSONL) |

## Prerequisites

- Docker Desktop with Compose v2, and 6 GB+ RAM for Docker
- An Azure subscription with:
  - a **Groq API key** (chat model `openai/gpt-oss-120b`), or an **Azure OpenAI** resource with a chat deployment and an
    embedding deployment when quota is available (`LLM_PROVIDER` / `EMBEDDING_PROVIDER` in `.env`)
  - a **Storage account** with a private container named `bank-policies`
- *(optional)* Postman, Azure CLI, and Python 3.11+ (only to regenerate the sample documents)

**The full click-by-click Azure and deployment guide, with every screenshot to capture, is in
[docs/DEPLOYMENT-MANUAL.md](docs/DEPLOYMENT-MANUAL.md).**

## Quick start

```powershell
# 1. secrets: creates .env with random local secrets, then paste your Azure values into .env
powershell -ExecutionPolicy Bypass -File scripts\new-env.ps1

# 2. start everything (15 containers: 8 services, 5 PostgreSQL, Qdrant, RabbitMQ)
docker compose up -d --build
docker compose ps                     # all (healthy)

# 3. upload the sample policy documents to Blob (via document-service) and ingest them into Qdrant
docker compose --profile tools run --rm tools python scripts/upload_sample_docs.py

# 4. end-to-end smoke test (B1-B7 + AI)
docker compose --profile tools run --rm tools python scripts/smoke_test.py
```

| URL | What |
|---|---|
| http://localhost:8080/ | Web UI (banking + AI Assistant + Admin) |
| http://localhost:8080/health | Aggregated health of every service |
| http://localhost:8080/docs | Gateway OpenAPI |
| http://localhost:6333/dashboard | Qdrant vector DB dashboard |
| http://localhost:15672 | RabbitMQ management (user `bank`, password from `.env`) |

The ADMIN user is seeded from `ADMIN_EMAIL` / `ADMIN_PASSWORD` in `.env`.

## Tests and evidence scripts

| Command | Purpose |
|---|---|
| `docker compose run --rm ai-assistant-service pytest -q` | Unit tests: guardrails, 429/timeout/content-filter handling, JSON validation, chunking, prompts |
| `docker compose --profile tools run --rm tools python scripts/smoke_test.py [--skip-ai]` | End-to-end checks through the gateway |
| `... python scripts/upload_sample_docs.py [--file <path>]` | Upload documents to Blob and ingest them (re-ingestion skips unchanged blobs) |
| `... python scripts/guardrail_tests.py` | Guardrail scenarios; writes `eval/results/guardrail_results.md` |
| `... python scripts/export_evidence.py` | Audit sample + PII scan, usage/cost summary, vector and Blob statistics |
| `... python eval/run_experiments.py` | Experiments E1-E5; writes CSVs and fills `docs/05-experiments.md` |

Postman: import `postman/bank-genai-capstone.postman_collection.json` and the environment file, set `adminPassword`, then run
the folders in order.

## Repository map

```
docker-compose.yml   .env.example   README.md
services/            8 microservices (FastAPI); services/_shared/common.py is vendored into each (scripts/sync_common.py)
prompts/             versioned prompt templates (rag_answer v0/v1/v2, transaction_explain v1, ...)
sample-docs/         fictional bank policy documents (PDF/DOCX/TXT) + demo-upload/ for the live demo
eval/                eval_set.csv (17 questions) + run_experiments.py (E1-E5)
docs/                01-06 assessment notes, architecture.md, DEPLOYMENT-MANUAL.md, SCREENSHOT-CHECKLIST.md,
                     Evidence-Report-Template.docx, diagrams/
postman/             API collection + environment
scripts/             env generator, smoke/guardrail tests, evidence export, document generator
tools/               helper image for the scripts (runs inside the compose network)
```

## Documentation (deliverables)

- D2 architecture: [docs/architecture.md](docs/architecture.md), plus `docs/diagrams/*.png|svg`
- 5.1 use cases: [docs/01-use-cases.md](docs/01-use-cases.md)
- 5.2 LLM fundamentals: [docs/02-llm-fundamentals.md](docs/02-llm-fundamentals.md)
- 5.3 prompt engineering: [docs/03-prompt-engineering.md](docs/03-prompt-engineering.md) and [prompts/](prompts/README.md)
- 5.4 RAG: [docs/04-rag-pipeline.md](docs/04-rag-pipeline.md)
- 5.5 experiments: [docs/05-experiments.md](docs/05-experiments.md)
- 5.6 governance: [docs/06-governance.md](docs/06-governance.md)

## Security notes

- No secrets in the code or in Git. All configuration comes from environment variables, and `.env` is in `.gitignore`.
- Only the gateway (and the Qdrant/RabbitMQ admin UIs, for evidence) are published to the host. `/internal/*` endpoints
  are never routed by the gateway, and they also require `INTERNAL_SERVICE_TOKEN`.
- The sample bank "Aurora Trust Bank" is fictional. Personalise the documents as described in the manual, Part 2.
