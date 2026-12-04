# Experiment summary

Run at 2026-12-04T12:47:11.790310+00:00  (eval set: 16 questions, QUICK mode: question subset, fewer repeats)

## E1

| Prompt variant | Accuracy (all questions) | Accuracy (RAG questions) | JSON format compliance | Avg tokens |
|---|---|---|---|---|
| rag_answer/v0 | 0.833 | 0.75 | 0.0 | 702.833 |
| rag_answer/v1 | 1.0 | 1.0 | 1.0 | 899.333 |
| rag_answer/v2 | 1.0 | 1.0 | 1.0 | 1196.333 |

## E2

| Temperature | Consistency (mean pairwise similarity, 3 runs) | Avg distinct answers out of 3 | Accuracy |
|---|---|---|---|
| 0.0 | 0.938 | 2 | 1.0 |
| 0.7 | 0.873 | 2.5 | 1.0 |
| 1.0 | 0.857 | 3 | 1.0 |

## E3

| Chunk size / overlap (tokens) | Chunks in collection | Retrieval hit rate | Correct citation | Answer accuracy | Avg prompt tokens |
|---|---|---|---|---|---|
| 300 / 60 | 15 | 1.0 | 1.0 | 1.0 | 1714.333 |
| 600 / 80 | 15 | 1.0 | 1.0 | 1.0 | 1714.333 |
| 1000 / 120 | 15 | 1.0 | 1.0 | 1.0 | 1714.333 |

## E4

| Top-k | Accuracy | Avg prompt tokens | Avg cost / question (USD) | Cost / 1,000 questions (USD) | Avg latency (ms) |
|---|---|---|---|---|---|
| 2 | 1.0 | 1,319 | 0.000510 | 0.51 | 920 |
| 4 | 1.0 | 1,670 | 0.000631 | 0.63 | 1,406 |
| 8 | 1.0 | 1,864 | 0.000688 | 0.69 | 973 |

## E5

| Mode | Unsupported statements (total) | Per answer | Answers with >=1 unsupported statement | Accuracy |
|---|---|---|---|---|
| RAG (grounded) | 1 | 0.33 | 1 | 1.0 |
| Model only | 10 | 3.33 | 3 | 0.0 |
