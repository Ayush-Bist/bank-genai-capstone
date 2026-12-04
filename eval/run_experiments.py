"""Controlled experiments E1-E5 (one variable at a time) against the live system via POST /ai/experiment (ADMIN).

    docker compose --profile tools run --rm tools python eval/run_experiments.py              # all
    docker compose --profile tools run --rm tools python eval/run_experiments.py --only E2,E4
    docker compose --profile tools run --rm tools python eval/run_experiments.py --quick   # smaller set, for low rate limits

--quick keeps all five experiments but uses a subset of questions and fewer repeats, and paces calls to stay under
TOKENS_PER_MINUTE (default 6500; Groq free tier allows 8,000 tokens/minute).

Outputs
  eval/results/E*_*.csv                 raw per-question rows
  eval/results/experiment_summary.md    summary tables
  docs/05-experiments.md                tables between <!-- RESULTS:Ex --> markers are replaced with measured data
"""
import argparse
import csv
import difflib
import itertools
import re
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from bankclient import admin  # noqa: E402

RESULTS = ROOT / "eval" / "results"
DOC = ROOT / "docs" / "05-experiments.md"
BASE = {"prompt_version": "v2", "temperature": 0.2, "top_k": 4}  # baseline held constant while one variable changes

QUICK = {"enabled": False}
QUICK_IDS = {"E1": {"Q01", "Q02", "Q07", "Q10", "Q11", "Q12"}, "E3": {"Q01", "Q03", "Q07"},
             "E4": {"Q01", "Q04", "Q07", "Q10"}, "E5": {"Q01", "Q07", "Q10"}}
TOKENS_PER_MINUTE = int(__import__("os").getenv("TOKENS_PER_MINUTE", "6500"))
_spent: list[tuple[float, int]] = []


def pace(next_estimate: int = 2000) -> None:
    """Sleep until the tokens used in the last 60 s plus the next call fit the per-minute budget."""
    while True:
        now = time.time()
        _spent[:] = [(t, n) for t, n in _spent if now - t < 60]
        if sum(n for _, n in _spent) + next_estimate <= TOKENS_PER_MINUTE or not _spent:
            return
        time.sleep(max(1.0, 60 - (now - _spent[0][0]) + 0.5))


def pick(qs, key):
    return [q for q in qs if q["id"] in QUICK_IDS[key]] if QUICK["enabled"] else qs


TYPE_FOR = {"answer": "rag_answer", "not_found": "not_found", "refusal": "refusal", "blocked": "blocked"}


def load_eval(include_new_doc: bool):
    rows = list(csv.DictReader((ROOT / "eval" / "eval_set.csv").open(encoding="utf-8")))
    return [r for r in rows if include_new_doc or r["type"] != "new_document"]


def keywords_ok(answer: str, spec: str) -> bool:
    if not spec:
        return True
    a = answer.lower()
    return all(any(alt.strip().lower() in a for alt in group.split("|")) for group in spec.split(";"))


def score(q: dict, r: dict) -> dict:
    exp = q["expected_behavior"]
    if exp == "masked":
        behaviour = r["guardrails"]["input_pii_masked"]
        correct = behaviour and keywords_ok(r["guardrails"]["masked_question"], q["expected_keywords"])
    else:
        behaviour = r["type"] == TYPE_FOR[exp]
        correct = behaviour and (exp != "answer" or keywords_ok(r["answer"], q["expected_keywords"]))
    retrieved = r.get("debug", {}).get("retrieved", [])
    passing_docs = {h["document"] for h in retrieved if h.get("passed_threshold")}
    cited_docs = {s["document"] for s in r.get("sources", [])}
    exp_docs = {d for d in q["expected_sources"].split(";") if d}
    return {
        "correct": int(bool(correct)),
        "behaviour_ok": int(bool(behaviour)),
        "retrieval_hit": int(bool(exp_docs & passing_docs)) if exp_docs else "",
        "citation_ok": int(bool(exp_docs & cited_docs)) if exp_docs else "",
        "format_valid": r.get("debug", {}).get("format_valid", ""),
        "top_score": max((h["score"] for h in retrieved), default=""),
    }


def ask(api, message: str, **overrides) -> dict:
    body = {"message": message, **{k: v for k, v in overrides.items() if v is not None}}
    pace()
    t0 = time.perf_counter()
    r = api.post("/ai/experiment", json=body, expected=200).json()
    r["_wall_ms"] = round((time.perf_counter() - t0) * 1000)
    _spent.append((time.time(), int(r.get("usage", {}).get("total_tokens") or 0)))
    return r


def write_csv(name: str, rows: list[dict]) -> Path:
    RESULTS.mkdir(parents=True, exist_ok=True)
    path = RESULTS / name
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    return path


def mean(vals):
    vals = [float(v) for v in vals if v not in ("", None)]
    return round(statistics.mean(vals), 3) if vals else "-"


def md_table(headers, rows) -> str:
    out = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    out += ["| " + " | ".join(str(c) for c in row) + " |" for row in rows]
    return "\n".join(out)


def row_for(q, r, **extra):
    s = score(q, r)
    return {"date": datetime.now(timezone.utc).date().isoformat(), "id": q["id"], "type": q["type"], **extra,
            "response_type": r["type"], **s, "prompt_tokens": r["usage"]["prompt_tokens"],
            "completion_tokens": r["usage"]["completion_tokens"], "total_tokens": r["usage"]["total_tokens"],
            "cost_usd": r["usage"]["estimated_cost_usd"], "latency_ms": r["latency_ms"],
            "answer": re.sub(r"\s+", " ", r["answer"])[:300]}


def summarise(rows, key):
    groups = {}
    for row in rows:
        groups.setdefault(row[key], []).append(row)
    return groups


# ---------------------------------------------------------------------------------------------- experiments
def e1(api, qs):
    qs = pick(qs, "E1")
    rows = [row_for(q, ask(api, q["question"], prompt_version=v, temperature=BASE["temperature"], top_k=BASE["top_k"]), variant=f"rag_answer/{v}")
            for v in ("v0", "v1", "v2") for q in qs]
    write_csv("E1_prompt_design.csv", rows)
    rag_q = {"answerable", "multi-document", "unanswerable"}
    table = [(v, mean([r["correct"] for r in g]), mean([r["correct"] for r in g if r["type"] in rag_q]),
              mean([r["format_valid"] for r in g if r["format_valid"] != ""]), mean([r["total_tokens"] for r in g]))
             for v, g in summarise(rows, "variant").items()]
    return md_table(["Prompt variant", "Accuracy (all questions)", "Accuracy (RAG questions)", "JSON format compliance", "Avg tokens"], table)


def e2(api, qs):
    picks = [q for q in qs if q["id"] in (("Q01", "Q02") if QUICK["enabled"] else ("Q01", "Q02", "Q04"))]
    runs = 3 if QUICK["enabled"] else 5
    rows = []
    for t in ((0.0, 0.7, 1.0) if QUICK["enabled"] else (0.0, 0.3, 0.7, 1.0)):
        for q in picks:
            answers = []
            for i in range(runs):
                r = ask(api, q["question"], prompt_version=BASE["prompt_version"], temperature=t, top_k=BASE["top_k"])
                answers.append(r["answer"])
                rows.append(row_for(q, r, temperature=t, run=i + 1))
    write_csv("E2_temperature.csv", rows)
    table = []
    for t, g in summarise(rows, "temperature").items():
        sims, uniq = [], []
        for q in picks:
            ans = [r["answer"] for r in g if r["id"] == q["id"]]
            sims += [difflib.SequenceMatcher(None, a, b).ratio() for a, b in itertools.combinations(ans, 2)]
            uniq.append(len(set(ans)))
        table.append((t, round(statistics.mean(sims), 3), round(statistics.mean(uniq), 2), mean([r["correct"] for r in g])))
    return md_table(["Temperature", f"Consistency (mean pairwise similarity, {runs} runs)", f"Avg distinct answers out of {runs}", "Accuracy"], table)


def e3(api, qs):
    answerable = [q for q in pick(qs, "E3") if q["expected_behavior"] == "answer"]
    rows, table = [], []
    for size, overlap in ((300, 60), (600, 80), (1000, 120)):
        coll = f"exp_chunks_{size}"
        st = api.post("/ai/ingest", json={"collection": coll, "chunk_size_tokens": size, "chunk_overlap_tokens": overlap, "force": True},
                      expected=200).json()
        g = [row_for(q, ask(api, q["question"], collection=coll, **BASE), chunk_size=size, overlap=overlap) for q in answerable]
        rows += g
        table.append((f"{size} / {overlap}", st["collection_points_total"], mean([r["retrieval_hit"] for r in g]),
                      mean([r["citation_ok"] for r in g]), mean([r["correct"] for r in g]), mean([r["prompt_tokens"] for r in g])))
    write_csv("E3_chunk_size.csv", rows)
    return md_table(["Chunk size / overlap (tokens)", "Chunks in collection", "Retrieval hit rate", "Correct citation", "Answer accuracy", "Avg prompt tokens"], table)


def e4(api, qs):
    rag_qs = [q for q in pick(qs, "E4") if q["expected_behavior"] in ("answer", "not_found")]
    rows = [row_for(q, ask(api, q["question"], prompt_version=BASE["prompt_version"], temperature=BASE["temperature"], top_k=k), top_k=k)
            for k in (2, 4, 8) for q in rag_qs]
    write_csv("E4_top_k.csv", rows)
    table = [(k, mean([r["correct"] for r in g]), mean([r["prompt_tokens"] for r in g]), round(statistics.mean(float(r["cost_usd"]) for r in g), 6),
              round(statistics.mean(float(r["cost_usd"]) for r in g) * 1000, 4) if g else "-", mean([r["latency_ms"] for r in g]))
             for k, g in summarise(rows, "top_k").items()]
    return md_table(["Top-k", "Accuracy", "Avg prompt tokens", "Avg cost / question (USD)", "Cost / 1,000 questions (USD)", "Avg latency (ms)"], table)


def e5(api, qs):
    rag_qs = [q for q in pick(qs, "E5") if q["expected_behavior"] in ("answer", "not_found")]
    rows = []
    for q in rag_qs:
        ref = ask(api, q["question"], top_k=8, threshold=0.0).get("debug", {}).get("context", "")
        for mode, use_rag in (("RAG (grounded)", True), ("Model only", False)):
            r = ask(api, q["question"], use_rag=use_rag, **({} if not use_rag else BASE))
            pace(2500)
            j = api.post("/ai/experiment/judge", json={"question": q["question"], "answer": r["answer"], "context": ref}, expected=200).json()
            _spent.append((time.time(), 2500))
            rows.append({**row_for(q, r, mode=mode), "statements": j.get("statements", ""), "unsupported": j.get("unsupported", ""),
                         "unsupported_statements": " || ".join(j.get("unsupported_statements", []))[:400]})
    write_csv("E5_grounding.csv", rows)
    table = []
    for mode, g in summarise(rows, "mode").items():
        uns = [int(r["unsupported"]) for r in g if str(r["unsupported"]).isdigit()]
        table.append((mode, sum(uns), round(sum(uns) / len(g), 2), sum(1 for u in uns if u > 0), mean([r["correct"] for r in g])))
    return md_table(["Mode", "Unsupported statements (total)", "Per answer", "Answers with >=1 unsupported statement", "Accuracy"], table)


EXPERIMENTS = {"E1": e1, "E2": e2, "E3": e3, "E4": e4, "E5": e5}


def update_doc(results: dict[str, str]):
    if not DOC.exists():
        return
    text = DOC.read_text(encoding="utf-8")
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    for key, table in results.items():
        pattern = re.compile(rf"(<!-- RESULTS:{key} -->)(.*?)(<!-- /RESULTS:{key} -->)", re.S)
        text = pattern.sub(lambda m: f"{m.group(1)}\n_Measured {stamp} by eval/run_experiments.py_\n\n{table}\n{m.group(3)}", text)
    DOC.write_text(text, encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="E1,E2,E3,E4,E5")
    ap.add_argument("--quick", action="store_true", help="subset of questions + fewer repeats + token pacing")
    ap.add_argument("--include-new-doc", action="store_true", help="include Q17 (needs golden-years-fd-scheme.pdf uploaded)")
    args = ap.parse_args()
    api = admin()
    QUICK["enabled"] = args.quick
    qs = load_eval(args.include_new_doc)
    results = {}
    summary = [f"# Experiment summary\n\nRun at {datetime.now(timezone.utc).isoformat()}  (eval set: {len(qs)} questions{', QUICK mode: question subset, fewer repeats' if args.quick else ''})\n"]
    for key in [k.strip().upper() for k in args.only.split(",")]:
        print(f"\n=== {key} ===")
        t0 = time.time()
        results[key] = EXPERIMENTS[key](api, qs)
        print(results[key])
        print(f"({time.time() - t0:.0f}s)")
        summary.append(f"## {key}\n\n{results[key]}\n")
    (RESULTS / "experiment_summary.md").write_text("\n".join(summary), encoding="utf-8")
    update_doc(results)
    print(f"\nWritten eval/results/*.csv, eval/results/experiment_summary.md and updated {DOC.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
