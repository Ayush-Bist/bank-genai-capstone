# Prompt templates (versioned assets)

Prompts are **data, not code**. The ai-assistant-service loads every `prompts/<template_id>/<version>.yaml`
at start-up (this folder is mounted read-only into the container). The active version is selected by
environment variables, so changing a prompt never needs a code change:

| Template | Versions | Selected by | Purpose |
|---|---|---|---|
| `rag_answer` | v0, v1, **v2** | `PROMPT_VERSION_RAG` (default `v2`) | Policy / product Q&A over retrieved chunks |
| `transaction_explain` | **v1** | `PROMPT_VERSION_TX` (default `v1`) | Plain-language transaction explanation with tool calling |
| `model_only` | v1 | experiment E5 only | Same question with no retrieval (to measure hallucination) |
| `eval_judge` | v1 | experiment E5 only | LLM-as-judge that counts unsupported statements |

Each file has these fields: `id`, `version`, `description`, `json_output`, `system`, `few_shot[]` and `user_template`.
Placeholders use `{{name}}`, so JSON braces in the examples are safe.

## Changelog

| Version | Date | Change | Evidence |
|---|---|---|---|
| rag_answer/v0 | 2026-12-04 | Plain baseline prompt with free-text output | E1 baseline |
| rag_answer/v1 | 2026-12-04 | Adds role, scope, grounding, refusals, tone and JSON output (no examples) | E1 |
| rag_answer/v2 | 2026-12-04 | v1 plus 3 few-shot examples: a normal answer, a not-found answer and an injection inside the question | E1 winner, so it is the production prompt |
| transaction_explain/v1 | 2026-12-04 | Tool-calling prompt for the transaction explanation | Demo step 16 |

To roll out a new version, add `vN.yaml`, run experiment E1 against the eval set, update
`PROMPT_VERSION_RAG` in `.env`, then call `POST /ai/prompts/reload` (ADMIN) or restart the service.
Every audit record stores the prompt template and version that produced the answer.
