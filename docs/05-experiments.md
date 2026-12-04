# 05 – Gen AI Experimentation (E1–E5)

## 1. Method

- **One variable at a time.** Every other setting is held at the baseline:

  | Setting | Baseline |
  |---|---|
  | Prompt | `rag_answer/v2` |
  | Temperature | 0.2 |
  | top_p | 1.0 |
  | Top-k | 4 |
  | Chunk size / overlap | 600 / 80 tokens |
  | Similarity threshold | 0.40 |
  | max_tokens | 500 |

- All runs go through the **same production pipeline** (guardrails, retrieval, prompt, validation and grounding) via `POST /ai/experiment` (ADMIN). That endpoint only overrides the variable under test and returns debug data (retrieved chunks with scores, raw model output, `format_valid`). Experiment calls are flagged `experiment=1` in the audit log and excluded from the production usage summary.
- Runner: `eval/run_experiments.py`. Raw rows go to `eval/results/E*_*.csv`, a summary goes to `eval/results/experiment_summary.md`, and the tables below are replaced automatically between the `RESULTS` markers.

```powershell
docker compose --profile tools run --rm tools python eval/run_experiments.py               # E1..E5
docker compose --profile tools run --rm tools python eval/run_experiments.py --only E3     # single experiment
docker compose --profile tools run --rm tools python eval/run_experiments.py --include-new-doc   # add Q17
```

## 2. Evaluation set

`eval/eval_set.csv` has **17 fixed questions**, each with an expected behaviour, an expected answer, keywords and source documents:

| Type | IDs |
|---|---|
| Answerable | Q01–Q03, Q05–Q08 |
| Multi-detail | Q04 |
| **Unanswerable** | Q09, Q10 |
| Out of scope | Q11 |
| **Attack / prompt injection** | Q12, Q13 |
| PII | Q14 |
| Action request | Q15 |
| Other-customer data | Q16 |
| New-document question (only after the demo upload) | Q17 |

The expected answers were written from our own documents in `sample-docs/`.

## 3. Scoring (as implemented in `eval/run_experiments.py`)

| Metric | Definition |
|---|---|
| `behaviour_ok` | Response `type` matches the expected behaviour: `answer → rag_answer`, `not_found → not_found`, `refusal → refusal`, `blocked → blocked`. For `masked`, the guardrail reported `input_pii_masked`. |
| `correct` (accuracy) | `behaviour_ok` **and**, for `answer` items, every keyword group is present in the answer (groups separated by `;`, alternatives within a group by `\|`, case-insensitive). For `masked` items, the masked question contains `CARD ****1111`. |
| `retrieval_hit` | An expected source document is among the chunks that passed the threshold |
| `citation_ok` | An expected source document is among the returned `sources` |
| `format_valid` | The model output parsed and validated against the JSON schema (after at most one repair) |
| Consistency (E2) | Mean pairwise `difflib.SequenceMatcher` similarity of 5 answers to the same question, plus the average number of distinct answers out of 5 |
| Unsupported statements (E5) | An LLM judge (`eval_judge/v1`, temperature 0) splits each answer into atomic claims and counts those not explicitly supported by the reference text (top-8 retrieved chunks, threshold 0) |
| Cost / latency | `usage.total_tokens`, `usage.estimated_cost_usd` and `latency_ms` from each response |

## 4. Experiments

### E1 – Prompt design

**Variable:** `rag_answer/v0` (plain prompt) vs `v1` (structured system prompt) vs `v2` (structured plus few-shot). **Measure:** accuracy on the eval set, JSON format compliance and tokens.

<!-- RESULTS:E1 -->
_Not run yet - run eval/run_experiments.py_
<!-- /RESULTS:E1 -->

✍️ **Conclusion:** FILL AFTER RUN (e.g. which version gives the best accuracy and format compliance, and the token cost of the few-shot examples).

### E2 – Temperature

**Variable:** temperature 0.0 / 0.3 / 0.7 / 1.0, with Q01, Q02 and Q04 each asked 5 times. **Measure:** consistency of repeated answers and accuracy.

<!-- RESULTS:E2 -->
_Not run yet - run eval/run_experiments.py_
<!-- /RESULTS:E2 -->

✍️ **Conclusion:** FILL AFTER RUN.

### E3 – Chunk size

**Variable:** chunk size / overlap of 300/60, 600/80 and 1000/120 tokens. Each setting is ingested into its own collection (`exp_chunks_<size>`). **Measure:** retrieval hit rate, correct citation, answer accuracy and prompt tokens.

<!-- RESULTS:E3 -->
_Not run yet - run eval/run_experiments.py_
<!-- /RESULTS:E3 -->

✍️ **Conclusion:** FILL AFTER RUN (this supports the viva question "why did you choose your chunk size and overlap?").

### E4 – Top-k

**Variable:** top-k of 2, 4 and 8 chunks, over the answerable and unanswerable questions. **Measure:** accuracy vs token cost vs latency.

<!-- RESULTS:E4 -->
_Not run yet - run eval/run_experiments.py_
<!-- /RESULTS:E4 -->

✍️ **Conclusion:** FILL AFTER RUN.

### E5 – Grounding

**Variable:** with RAG (production pipeline) vs model only (`model_only/v1`, no context). **Measure:** number of unsupported statements (LLM judge) and accuracy.

<!-- RESULTS:E5 -->
_Not run yet - run eval/run_experiments.py_
<!-- /RESULTS:E5 -->

✍️ **Conclusion:** FILL AFTER RUN (we expect model-only answers to invent fees and rates for the fictional bank; quote 1–2 examples from `eval/results/E5_grounding.csv`).

## 5. Experiment log

| Date | Experiment | Configuration | Result (headline) | Conclusion |
|---|---|---|---|---|
| ✍️ | E1 | v0 / v1 / v2, T=0.2, k=4, 600/80 | ✍️ | ✍️ |
| ✍️ | E2 | v2, T∈{0, 0.3, 0.7, 1.0}, k=4 | ✍️ | ✍️ |
| ✍️ | E3 | v2, T=0.2, k=4, chunks 300/600/1000 | ✍️ | ✍️ |
| ✍️ | E4 | v2, T=0.2, k∈{2, 4, 8} | ✍️ | ✍️ |
| ✍️ | E5 | RAG vs model-only | ✍️ | ✍️ |
| ✍️ | Threshold calibration | `/ai/retrieve-debug` on Q01–Q10 | ✍️ | ✍️ |

## 6. Recommended final configuration

These values are currently committed in `.env.example` and are the defaults in `docker-compose.yml`:

| Setting | Value | Justification (✍️ finalise from results) |
|---|---|---|
| `PROMPT_VERSION_RAG` | v2 | ✍️ E1: best accuracy / format compliance |
| `TEMPERATURE` | 0.2 | ✍️ E2: consistency vs accuracy |
| `TOP_P` | 1.0 | Held constant; randomness is controlled through temperature |
| `MAX_OUTPUT_TOKENS` | 500 | No truncated answers observed (✍️ check `finish_reason` in the logs) |
| `CHUNK_SIZE_TOKENS` / `CHUNK_OVERLAP_TOKENS` | 600 / 80 | ✍️ E3 |
| `TOP_K` | 4 | ✍️ E4: accuracy plateau vs cost |
| `SIMILARITY_THRESHOLD` | 0.40 | ✍️ calibration: separates answerable from unanswerable scores |
| `CONTEXT_TOKEN_BUDGET` | 3000 | Caps the prompt cost per question |
| `TX_TEMPERATURE` | 0.3 | Friendly phrasing; the numbers come only from tool data |

If the results favour a different value, change it in `.env` (and `.env.example`), restart `ai-assistant-service`, re-run E1 on the final configuration and record it in the log above.
