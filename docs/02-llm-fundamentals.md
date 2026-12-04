# 02 – LLM Fundamentals: How They Shape the AI Service

## 1. Short note: tokens, context window, hallucination and grounding

**Tokens.** An LLM reads and writes *tokens*, which are pieces of words (about 4 characters of English each). Price, latency and limits are all counted in tokens: *prompt tokens* (system prompt, few-shot examples, retrieved context and the question) plus *completion tokens* (the answer). The Azure OpenAI response returns these counts in its `usage` field.

**Context window.** This is the maximum number of tokens (prompt plus completion) that the model can attend to in one call. GPT-4o-mini and GPT-4.1-mini have a context window of 128k tokens or more. Anything outside the window is invisible to the model. A larger prompt also costs more, is slower, and dilutes the relevant facts ("lost in the middle"). We therefore keep prompts deliberately small.

**Hallucination.** The model predicts plausible text, not verified facts. Asked about a fee it has never seen, it will often produce a confident, realistic and *wrong* number.

**Why grounding is essential in a bank.** A wrong fee, interest rate, dispute deadline or eligibility rule harms customers, breaches fair-practice obligations, and creates complaints and regulatory risk. Grounding means:

- the model answers only from retrieved, approved bank documents;
- it must cite them;
- if nothing relevant is retrieved, the system says "not found" **without calling the model**.

This turns the model from a source of facts into a summariser of approved facts.

## 2. How the code implements these ideas

| Concept | Implementation | Where |
|---|---|---|
| Token counting and logging | Every chat call logs `prompt_tokens`, `completion_tokens` and `total_tokens` read from `response.usage`, plus the `estimated_prompt_tokens` (tiktoken `o200k_base`), deployment, prompt version, temperature, top_p, max_tokens, finish reason, latency and retry attempts (`llm_call` log event). Embedding calls log `tokens` (`embedding_call`). | `services/ai-assistant-service/app/llm.py` |
| Token usage in the API response | Every `/ai/chat` response has `usage: {prompt_tokens, completion_tokens, total_tokens, embedding_tokens, llm_calls, estimated_cost_usd}` | `app/chat.py` → `_finish` |
| Token usage in the audit log | The same counts and cost are stored per request | `app/audit.py` (`ai_audit` table) |
| Maximum input size | `MAX_INPUT_CHARS=2000`. A longer message is **rejected** with HTTP 413 `INPUT_TOO_LONG`, and the message states the limit. We reject rather than truncate because silently cutting a question can change its meaning. 2,000 characters is about 500 tokens, enough for any genuine banking question, and it bounds cost and regex runtime. A hard cap of 20,000 characters at the schema level protects the service itself. | `app/chat.py` |
| Context-window guard | Before each call, the estimated prompt tokens plus `max_tokens` are checked against `MODEL_CONTEXT_WINDOW` (128000). If exceeded, the call fails with `CONTEXT_WINDOW_EXCEEDED` and the model is not called. | `app/llm.py` |
| Retrieved-context budget | `CONTEXT_TOKEN_BUDGET=3000`. Chunks are added in score order until the budget is reached, and lower-ranked chunks are dropped. | `app/rag.py` → `retrieve()` |
| Configurable parameters | `TEMPERATURE`, `TOP_P`, `MAX_OUTPUT_TOKENS`, `TX_TEMPERATURE`, `TX_MAX_OUTPUT_TOKENS` come from env vars. They are always passed explicitly and recorded in the audit log. | `app/config.py` |

### Parameter choices per task

| Task | temperature | top_p | max_tokens | Justification |
|---|---|---|---|---|
| Policy Q&A (RAG) | **0.2** | 1.0 | 500 | Factual extraction from context: low randomness gives repeatable answers (tested in E2). 500 tokens fits a 4-sentence JSON answer with margin. |
| Transaction explanation | **0.3** | 1.0 | 600 | Slightly more natural phrasing for a friendly summary. The numbers still come only from tool results. 600 tokens fits a bulleted list of up to about 10 transactions. |
| JSON repair retry | 0.0 | 1.0 | 500 | Deterministic re-formatting |
| LLM-as-judge (E5) | 0.0 | 1.0 | 600 | Evaluation must be reproducible |
| top_p | 1.0 everywhere | – | – | We control randomness with temperature only. We change one sampling knob at a time and do not tune both. |

## 3. Cost model

```
cost/question = prompt_tokens/1e6 × P_in + completion_tokens/1e6 × P_out + embedding_tokens/1e6 × P_emb
cost/1,000 questions = 1,000 × average cost/question   (from the audit log)
```

Prices are set through `PRICE_INPUT_PER_1M`, `PRICE_OUTPUT_PER_1M` and `PRICE_EMBEDDING_PER_1M`. **Model used: Groq `openai/gpt-oss-120b`** (Azure OpenAI quota was exhausted, see README). Groq raised this model's price on 1 Dec 2026 to **$0.33 per 1M input and $0.71 per 1M output tokens** (from $0.15 / $0.60); confirm on groq.com/pricing before you report. Embeddings run locally (`BAAI/bge-small-en-v1.5`), so `PRICE_EMBEDDING_PER_1M=0`. gpt-oss is a reasoning model: its hidden reasoning tokens are billed as completion tokens and are included in `usage.completion_tokens`, so `REASONING_EFFORT=low` keeps cost and latency down.

**Illustrative pre-run ESTIMATE (not measured).** Assumptions: gpt-4o-mini Global Standard at $0.15 per 1M input tokens and $0.60 per 1M output tokens; text-embedding-3-small at $0.02 per 1M tokens; a typical RAG question uses about 1,600 prompt tokens (system prompt, 3 few-shot examples, 4 chunks), about 120 completion tokens and about 20 embedding tokens.

| Component | Tokens | Cost |
|---|---|---|
| Prompt | 1,600 | 1,600 × 0.15 / 1e6 = $0.000240 |
| Completion | 120 | 120 × 0.60 / 1e6 = $0.000072 |
| Query embedding | 20 | 20 × 0.02 / 1e6 = $0.0000004 |
| **Per question** | | **≈ $0.00031** |
| **Per 1,000 questions** | | **≈ $0.31** |

Guardrail refusals, injection blocks and "not found" answers cost about $0 in chat tokens, so the blended cost per question is lower.

### Measured values (from the token logs)

Measured on 2026-12-04 from `GET /ai/usage/summary` (audit log of all assistant requests made while testing; evidence S40):

| Metric | Value |
|---|---|
| Requests in the audit log | 104 |
| Requests that called the LLM | 71 (the other 33 were refused, blocked, escalated, rate-limited or stopped by the threshold before any LLM call) |
| Avg prompt tokens per LLM request | 1,726 |
| Avg completion tokens per LLM request | 108 (includes gpt-oss reasoning tokens) |
| Cost per 1,000 questions (LLM-answered) | $0.65 |
| Cost per 1,000 questions (all requests) | $0.44 |
| Model and price used | Groq openai/gpt-oss-120b, $0.33 / $0.71 per 1M (embeddings local, $0) |

**How the token logs changed a design decision** (viva question). The `llm_call` logs showed that gpt-oss-120b's hidden reasoning tokens are counted in `completion_tokens`, so the original `max_tokens = 500` left too little room on some transaction explanations. We raised `MAX_OUTPUT_TOKENS` to 1200, set `REASONING_EFFORT=low` and checked the logs again: 118 calls, `finish_reason` never `length`, at most 333 completion tokens. The logs also showed that the three few-shot examples in prompt v2 add about 300 prompt tokens per call (+33 %); E1 showed v1 and v2 equally accurate on the test subset, and we kept v2 for its safer not-found and injection behaviour, accepting about $0.0001 more per question. E4 showed top-k 8 adds 41 % prompt tokens with no accuracy gain, so top-k stays at 4.
