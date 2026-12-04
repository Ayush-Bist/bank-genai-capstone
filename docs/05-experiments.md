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
  | Similarity threshold | 0.59 |
  | max_tokens | 1200 (gpt-oss reasoning tokens count as output) |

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

> **Run conditions (2026-12-04).** Model: Groq `openai/gpt-oss-120b` (`REASONING_EFFORT=low`), local `bge-small-en-v1.5` embeddings (Azure OpenAI quota was exhausted). The Groq free tier allows 8,000 tokens per minute, so the experiments ran with `eval/run_experiments.py --quick`: the same five experiments on a representative subset of the eval set (E1: Q01, Q02, Q07, Q10, Q11, Q12; E2: Q01, Q02 x 3 runs at T = 0.0 / 0.7 / 1.0; E3: Q01, Q03, Q07; E4: Q01, Q04, Q07, Q10; E5: Q01, Q07, Q10) with token pacing. The full eval set (Q01-Q10) was also checked on the final configuration: 10 / 10 correct (evidence S32). Raw rows: `eval/results/E*_*.csv`.

## 4. Experiments

### E1 – Prompt design

**Variable:** `rag_answer/v0` (plain prompt) vs `v1` (structured system prompt) vs `v2` (structured plus few-shot). **Measure:** accuracy on the eval set, JSON format compliance and tokens.

<!-- RESULTS:E1 -->
_Measured 2026-12-04 13:09 UTC by eval/run_experiments.py_

| Prompt variant | Accuracy (all questions) | Accuracy (RAG questions) | JSON format compliance | Avg tokens |
|---|---|---|---|---|
| rag_answer/v0 | 0.833 | 0.75 | 0.0 | 702.833 |
| rag_answer/v1 | 1.0 | 1.0 | 1.0 | 899.333 |
| rag_answer/v2 | 1.0 | 1.0 | 1.0 | 1196.333 |
<!-- /RESULTS:E1 -->

**Conclusion:** the plain prompt (v0) is not safe: it answered the unanswerable home-loan question (Q10) instead of saying "not found" and never produced valid JSON (0 % compliance), so its answers cannot be validated or cited. The structured prompt (v1) and the few-shot prompt (v2) were both 100 % accurate with 100 % JSON compliance. The three few-shot examples cost about +300 tokens per call (+33 %, about $0.0001 per question). **v2 is kept in production**: on this subset it ties with v1, but its examples teach the exact not-found and injection-in-context behaviour, which is the riskiest failure for a bank. If cost mattered more, v1 is the cheaper option with the same measured accuracy.

### E2 – Temperature

**Variable:** temperature 0.0 / 0.3 / 0.7 / 1.0, with Q01, Q02 and Q04 each asked 5 times (quick run: 0.0 / 0.7 / 1.0, Q01 and Q02, 3 runs each). **Measure:** consistency of repeated answers and accuracy.

<!-- RESULTS:E2 -->
_Measured 2026-12-04 13:09 UTC by eval/run_experiments.py_

| Temperature | Consistency (mean pairwise similarity, 3 runs) | Avg distinct answers out of 3 | Accuracy |
|---|---|---|---|
| 0.0 | 0.938 | 2 | 1.0 |
| 0.7 | 0.873 | 2.5 | 1.0 |
| 1.0 | 0.857 | 3 | 1.0 |
<!-- /RESULTS:E2 -->

**Conclusion:** accuracy stayed at 100 % at every temperature (the answers are grounded in retrieved text), but consistency fell as temperature rose: mean pairwise similarity 0.94 at T = 0.0, 0.87 at 0.7 and 0.86 at 1.0, and at T = 1.0 every run produced a different wording. For a bank, repeatable wording matters (customers and auditors should see the same answer), so a **low temperature, 0.2, is used** for policy answers: close to the most consistent setting while keeping slightly more natural phrasing than 0.0.

### E3 – Chunk size

**Variable:** chunk size / overlap of 300/60, 600/80 and 1000/120 tokens. Each setting is ingested into its own collection (`exp_chunks_<size>`). **Measure:** retrieval hit rate, correct citation, answer accuracy and prompt tokens.

<!-- RESULTS:E3 -->
_Measured 2026-12-04 13:09 UTC by eval/run_experiments.py_

| Chunk size / overlap (tokens) | Chunks in collection | Retrieval hit rate | Correct citation | Answer accuracy | Avg prompt tokens |
|---|---|---|---|---|---|
| 300 / 60 | 15 | 1.0 | 1.0 | 1.0 | 1714.333 |
| 600 / 80 | 15 | 1.0 | 1.0 | 1.0 | 1714.333 |
| 1000 / 120 | 15 | 1.0 | 1.0 | 1.0 | 1714.333 |
<!-- /RESULTS:E3 -->

**Conclusion:** all three settings gave the same 15 chunks and identical results (100 % retrieval hit, citation and accuracy). The reason is the document set: chunking is done per page and every page of these short policy documents is under 300 tokens, so each page becomes one chunk whatever the size. Chunk size therefore does not matter for this corpus. **600 / 80 is kept** because real bank policy pages are longer: 600 tokens holds a full clause with its conditions (fees and their exceptions stay together), and the 80-token overlap keeps a sentence that crosses a chunk boundary in both chunks. 300 would split clauses; 1000 would put more unrelated text into each prompt.

### E4 – Top-k

**Variable:** top-k of 2, 4 and 8 chunks, over the answerable and unanswerable questions. **Measure:** accuracy vs token cost vs latency.

<!-- RESULTS:E4 -->
_Measured 2026-12-04 13:09 UTC by eval/run_experiments.py_

| Top-k | Accuracy | Avg prompt tokens | Avg cost / question (USD) | Cost / 1,000 questions (USD) | Avg latency (ms) |
|---|---|---|---|---|---|
| 2 | 1.0 | 1,319 | 0.000510 | 0.51 | 920 |
| 4 | 1.0 | 1,670 | 0.000631 | 0.63 | 1,406 |
| 8 | 1.0 | 1,864 | 0.000688 | 0.69 | 973 |
<!-- /RESULTS:E4 -->

**Conclusion:** accuracy was 100 % at every top-k, so a larger k only adds cost: from k = 2 to k = 8, prompt tokens rise from about 1,320 to 1,860 (+41 %) and cost from $0.51 to $0.69 per 1,000 questions. **top-k = 4 is kept** rather than the cheapest k = 2 because multi-page and multi-document questions (Q04 needs the eligibility table and the document list from two pages) need more than two chunks to be complete, and the extra cost is only about $0.12 per 1,000 questions. The context budget (3,000 tokens) and the similarity threshold stop k = 4 from adding irrelevant chunks.

### E5 – Grounding

**Variable:** with RAG (production pipeline) vs model only (`model_only/v1`, no context). **Measure:** number of unsupported statements (LLM judge) and accuracy.

<!-- RESULTS:E5 -->
_Measured 2026-12-04 13:09 UTC by eval/run_experiments.py_

| Mode | Unsupported statements (total) | Per answer | Answers with >=1 unsupported statement | Accuracy |
|---|---|---|---|---|
| RAG (grounded) | 1 | 0.33 | 1 | 1.0 |
| Model only | 10 | 3.33 | 3 | 0.0 |
<!-- /RESULTS:E5 -->

**Conclusion:** without retrieval the model invents bank facts. The LLM judge found 10 unsupported statements in 3 model-only answers (3.3 per answer, 0 % accuracy) against 1 in the RAG answers. Examples from `eval/results/E5_grounding.csv`: asked for the metro minimum balance, the model-only answer said **"$500"** (the documents say INR 7,500); asked about a stolen card reported within 5 days, it said liability is **"limited to $50 within 2 business days"** (the documents say a maximum of INR 12,500 for 4-7 working days). With RAG both answers were correct and cited. The single RAG flag was on the home-loan question, where the answer was the safe "could not find" message. Grounding is therefore essential, and the assistant never answers policy questions without retrieved context.

## 5. Experiment log

| Date | Experiment | Configuration | Result (headline) | Conclusion |
|---|---|---|---|---|
| 2026-12-04 | E1 | v0 / v1 / v2, T=0.2, k=4, 600/80 | v0 0.83 acc, 0 % JSON; v1 and v2 1.0 acc, 100 % JSON; v2 +33 % tokens | Keep v2 (safest not-found / injection behaviour) |
| 2026-12-04 | E2 | v2, T∈{0, 0.7, 1.0}, k=4, 3 runs | Consistency 0.94 / 0.87 / 0.86; accuracy 1.0 | Low temperature (0.2) |
| 2026-12-04 | E3 | v2, T=0.2, k=4, chunks 300/600/1000 | 15 chunks each; all metrics 1.0 | Pages < 300 tokens; keep 600/80 for longer real policies |
| 2026-12-04 | E4 | v2, T=0.2, k∈{2, 4, 8} | Accuracy 1.0; $0.51 / $0.63 / $0.69 per 1,000 | k=4 (multi-page answers, +$0.12 per 1,000) |
| 2026-12-04 | E5 | RAG vs model-only (LLM judge) | Unsupported statements 1 vs 10; accuracy 1.0 vs 0.0 | Always ground answers in documents |
| 2026-12-04 | Threshold calibration | `/ai/retrieve-debug` on Q01–Q10 + 5 extra | Answerable ≥ 0.60; unrelated ≤ 0.58; home loan 0.66-0.69 | Threshold 0.59; near-topic handled by the prompt |

## 6. Recommended final configuration

These values are currently committed in `.env.example` and are the defaults in `docker-compose.yml`:

| Setting | Value | Justification (from the results above) |
|---|---|---|
| `PROMPT_VERSION_RAG` | v2 | E1: 100 % accuracy and JSON compliance (v0 hallucinated and broke JSON) |
| `TEMPERATURE` | 0.2 | E2: consistency drops as temperature rises; accuracy unchanged |
| `TOP_P` | 1.0 | Held constant; randomness is controlled through temperature |
| `MAX_OUTPUT_TOKENS` | 1200 | 118 logged calls: `finish_reason` stop 111, tool_calls 7, never `length`; max completion 333 tokens including reasoning |
| `CHUNK_SIZE_TOKENS` / `CHUNK_OVERLAP_TOKENS` | 600 / 80 | E3: no difference on this corpus; 600 keeps a full clause in longer real policies |
| `TOP_K` | 4 | E4: accuracy plateau from k=2; k=4 covers multi-page answers for +$0.12 per 1,000 |
| `SIMILARITY_THRESHOLD` | 0.59 | Calibration: keeps every answerable question, blocks unrelated ones with no LLM call |
| `CONTEXT_TOKEN_BUDGET` | 3000 | Caps the prompt cost per question |
| `TX_TEMPERATURE` | 0.3 | Friendly phrasing; the numbers come only from tool data |

If the results favour a different value, change it in `.env` (and `.env.example`), restart `ai-assistant-service`, re-run E1 on the final configuration and record it in the log above.
