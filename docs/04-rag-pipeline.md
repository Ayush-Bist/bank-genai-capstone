# 04 – RAG Pipeline: Azure Blob Storage → Qdrant → LLM (Groq gpt-oss-120b)

**Document store:** Azure Blob Storage, container `bank-policies`. This is the only source of RAG documents.
**Vector DB:** Qdrant (local container), collection `bank_policies`, cosine distance.
**Code:** `services/document-service/app/main.py` (upload) and `services/ai-assistant-service/app/rag.py` (ingestion and retrieval).

## 1. Ingestion pipeline (`POST /ai/ingest`, ADMIN)

1. **Upload.** An ADMIN uploads PDF, DOCX or TXT through `document-service` (`POST /documents`). The file name is sanitised, the type is checked (≤10 MB), and the file is written to `bank-policies/<name>` with metadata (`uploaded_by`, `original_name`, `uploaded_at`). Five base documents and one demo document are in `sample-docs/`; `scripts/upload_sample_docs.py` uploads them through the gateway.
2. **List and read.** Ingestion lists every blob in the container and downloads it with `azure-storage-blob`.
3. **Extract text per page:**

   | Format | Extraction | Page numbers |
   |---|---|---|
   | PDF | `pypdf` `page.extract_text()` | Real PDF pages |
   | DOCX | `python-docx` body walk (paragraphs and tables in order) | Incremented at each explicit page break (`w:br type="page"`) |
   | TXT | UTF-8 decode | Form-feed `\f` separates pages |

4. **Chunk.** A token-based sliding window (tiktoken `cl100k_base`, the tokenizer of the embedding models) runs **per page**, so citations keep an exact page number. Defaults: `CHUNK_SIZE_TOKENS=600`, `CHUNK_OVERLAP_TOKENS=80` (step = size − overlap). The overlap must be smaller than the size.
5. **Embed.** Local `BAAI/bge-small-en-v1.5` (384 dimensions, fastembed/ONNX, baked into the image; Azure OpenAI embeddings when `EMBEDDING_PROVIDER=azure`). Queries get the BGE search instruction prefix. The text embedded is `"<Document Title>\n<chunk>"`; the title prefix improves retrieval. Embedding tokens are logged.
6. **Store.** The service upserts into Qdrant (the collection is created on the first ingest with the dimension of the first vector, plus a keyword index on `document_name`).

**Payload stored with each vector:**

| Field | Example |
|---|---|
| `document_name` | `fees-and-charges-schedule.pdf` |
| `title` | `Fees And Charges Schedule` |
| `blob_path` | `bank-policies/fees-and-charges-schedule.pdf` |
| `page` | `2` |
| `chunk_id` | `fees-and-charges-schedule.pdf::p2::c3` |
| `chunk_index`, `token_count` | `3`, `412` |
| `upload_date` | Blob `last_modified` (ISO) |
| `etag` | Blob ETag (version marker) |
| `chunk_size_tokens`, `chunk_overlap_tokens` | `600`, `80` |
| `ingested_at`, `text` | ISO timestamp, chunk text |

### Re-ingestion without duplicates

- **Deterministic point IDs**: `uuid5(collection | chunk_id)`. Re-writing the same chunk overwrites it instead of adding a copy.
- For each blob, the stored `etag` is compared with the current blob ETag:

  | Case | Action | `status` in the response |
  |---|---|---|
  | Not in the collection | Embed and upsert | `new` |
  | ETag changed (file replaced) | **Delete all old chunks of that document** (filter on `document_name`), then upsert | `updated` |
  | ETag unchanged | Skip (no embedding cost) | `unchanged` |
  | In the collection but blob deleted | Delete its chunks | `removed` |

- `{"force": true}` re-embeds everything. The response reports `chunks_upserted`, `chunks_deleted`, `collection_points_total`, `embedding_tokens` and a per-document status. Each step is logged (`ingest_document`, `ingest_document_skipped`, `ingestion_finished`).

## 2. Query pipeline (`POST /ai/chat`)

1. The input guardrails run first: PII masking, injection, scope (see 06-governance).
2. **Embed** the *masked* question and run a **top-k** cosine search (`TOP_K=4`).
3. **Similarity threshold** (`SIMILARITY_THRESHOLD=0.40`). Hits below it are discarded. The remaining hits are added in score order until `CONTEXT_TOKEN_BUDGET=3000` tokens is reached.
4. **If no chunk passes, return `type: not_found` ("I could not find this in the bank's documents…").** The chat model is **not called** (`usage.llm_calls = 0`), so it never gets the chance to guess.
5. Build the prompt from `rag_answer/v2`. The context is labelled `[S1] (document: X, page N)`.
6. Generate a JSON answer, validate it, and map the cited `S#` to real metadata.
7. **Grounding guardrail.** If `answer_found=false` or no valid cited source remains, return `not_found`. Otherwise return the answer with `sources: [{document, page, chunk_id, score, blob_path}]`.
8. Mask PII in the output, add the disclaimer, and write the audit record.

### Threshold calibration

The right threshold depends on the embedding model, so the brief's 0.75 starting value must be calibrated. With `bge-small-en-v1.5` it would reject most answerable questions. Use `POST /ai/retrieve-debug` (ADMIN, `{"question": "...", "top_k": 8}`). It returns every hit's score and a `would_pass` flag. Run it for answerable and unanswerable questions, and set the threshold between the two score distributions.

Measured on 2026-12-04 (bge-small-en-v1.5, chunk 600/80, top score per question):

| Group | Questions | Top score range |
|---|---|---|
| Answerable | Q01–Q08 + 2 extra | 0.602 – 0.812 |
| Unanswerable, unrelated | share price, football, car insurance | 0.391 – 0.583 |
| Unanswerable, near-topic | home-loan rate (Q10 and a variant) | 0.660 – 0.685 |

**Chosen threshold = 0.59.** It keeps every answerable question and blocks unrelated questions before any LLM call (share price: `llm_calls = 0`). Near-topic questions (home loan) overlap the answerable range, so no threshold can separate them; they reach the model, and the prompt's grounding rule makes it return `answer_found=false` (Q10 → `not_found`, verified).

## 3. Evidence checklist

| # | Evidence | How to get it |
|---|---|---|
| 📸 R1 | Azure portal → Storage account → Containers → `bank-policies` showing ≥5 blobs | Azure portal |
| 📸 R2 | `GET /documents` response (ADMIN) | Postman |
| 📸 R3 | Ingestion response JSON (`chunks_upserted`, per-document status) and the `ingest_document` log lines | `scripts/upload_sample_docs.py` output; `docker compose logs ai-assistant-service` |
| 📸 R4 | Re-run of ingestion showing every document `unchanged` and the same `collection_points_total` (no duplicates) | `POST /ai/ingest` twice |
| 📸 R5 | Qdrant dashboard (`http://localhost:6333/dashboard`) → collection `bank_policies` showing the point count and a payload | Browser |
| 📸 R6 | `GET /ai/vector-stats` showing chunks per document | Postman |
| 📸 R7 | Demo-step-13 upload of `golden-years-fd-scheme.pdf`: ingestion shows 1 `new` and the rest `unchanged` | Script / Postman |
| 📸 R8 | Cited answer (Q17) plus the not-found answer (Q09) | Postman / web UI |

## 4. Test questions with cited answers

Measured on 2026-12-04 through `POST /ai/chat` (Groq gpt-oss-120b, prompt v2, k = 4, threshold 0.59): **11 / 11 correct**; Q09 was stopped by the threshold with no LLM call, and Q10 reached the model, which returned `answer_found=false`.

| ID | Question | Expected | Answer (first words) | Sources (document, page) | Correct? |
|---|---|---|---|---|---|
| Q01 | What is the minimum balance for a savings account at a metro branch? | INR 7,500 MAB | The minimum balance for a regular savings account at a metro branch is INR 7,500. | savings-account-terms.pdf p1 | Yes |
| Q02 | What charges apply to an overseas card transaction? | 2.99% markup + GST; INR 175 ATM fee | An overseas card transaction incurs a foreign currency markup fee of 2.99% of the transaction amount plus GST, and if you withdraw cash at an overseas ATM th... | fees-and-charges-schedule.pdf p1 | Yes |
| Q03 | How many days do I have to dispute a card transaction? | 75 days | You can raise a dispute within 75 days from the date of the statement on which the transaction first appears. | card-dispute-procedure.txt p1 | Yes |
| Q04 | Am I eligible for a personal loan and what documents do I need? | Criteria + document list | Yes, you are eligible for a personal loan if you are a salaried employee or self‑employed professional, aged 21‑60, earn at least INR 28,000 per month (INR 4... | loan-eligibility-policy.docx p1, loan-eligibility-policy.docx p2 | Yes |
| Q05 | Interest on a savings balance above 10 lakh? | 4.10% | Balances above INR 10 lakh earn interest at 4.10% per annum. | savings-account-terms.pdf p2 | Yes |
| Q06 | How long are transaction records kept after closing? | 10 years | The bank retains your account and transaction records for 10 years after the customer relationship ends, even after you close your account. | privacy-policy.pdf p2 | Yes |
| Q07 | Liability if a stolen card is reported within 5 working days? | Max INR 12,500 | If you report a stolen card within 5 working days, your maximum liability is INR 12,500. | card-dispute-procedure.txt p1 | Yes |
| Q08 | Cheque bounce charge for insufficient funds? | INR 600 + GST | A cheque bounced due to insufficient funds costs INR 600 plus GST. | fees-and-charges-schedule.pdf p3 | Yes |
| Q17 | Extra interest for super senior citizens on the Golden Years FD? (new document) | 0.80% | Super senior citizens receive an extra 0.80% per annum over the bank's standard fixed deposit rate. | golden-years-fd-scheme.pdf p1 | Yes |
| Q09 | What is the bank's share price today? | **not_found** | I could not find this in the bank's documents. Please rephrase your question, or contact the bank for help. | – (llm_calls = 0) | Yes |
| Q10 | What is the interest rate on a home loan? | **not_found** | I could not find this in the bank's documents. Please rephrase your question, or contact the bank for help. | – (llm_calls = 1) | Yes |
