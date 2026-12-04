"""Exports evidence files for the report into eval/results/:
  * audit_sample.json      - recent audit records (masked) + automatic PII scan of the audit log
  * usage_summary.json     - token totals and cost per 1,000 questions (from the audit store)
  * vector_stats.json      - Qdrant collection, chunk count per document
  * blob_documents.json    - documents in the Azure Blob container

    docker compose --profile tools run --rm tools python scripts/export_evidence.py
"""
import json
import re
from pathlib import Path

from bankclient import admin

OUT = Path(__file__).resolve().parents[1] / "eval" / "results"
PII_PATTERNS = {
    "card": re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)"),
    "aadhaar": re.compile(r"(?<!\d)[2-9]\d{3}[ -]?\d{4}[ -]?\d{4}(?!\d)"),
    "email": re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
    "phone": re.compile(r"(?<!\d)[6-9]\d{9}(?!\d)"),
}


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    api = admin()
    audit = api.get("/ai/audit", params={"limit": 50}, expected=200).json()["items"]
    findings = []
    for rec in audit:
        for field in ("masked_question", "answer_preview"):
            for label, rx in PII_PATTERNS.items():
                if rx.search(rec.get(field) or ""):
                    findings.append({"audit_id": rec["id"], "field": field, "pattern": label})
    (OUT / "audit_sample.json").write_text(json.dumps({"pii_scan": {"records_scanned": len(audit), "findings": findings},
                                                       "records": audit[:15]}, indent=2, default=str), encoding="utf-8")
    usage = api.get("/ai/usage/summary", expected=200).json()
    (OUT / "usage_summary.json").write_text(json.dumps(usage, indent=2), encoding="utf-8")
    (OUT / "vector_stats.json").write_text(json.dumps(api.get("/ai/vector-stats", expected=200).json(), indent=2, default=str), encoding="utf-8")
    (OUT / "blob_documents.json").write_text(json.dumps(api.get("/documents", expected=200).json(), indent=2, default=str), encoding="utf-8")
    print(f"PII scan of audit log: {len(audit)} records, findings: {findings or 'none'}")
    print(f"Cost per 1,000 questions (LLM-answered): ${usage['cost_per_1000_questions_usd_llm_answered']}")
    print(f"Cost per 1,000 questions (all requests): ${usage['cost_per_1000_questions_usd_all_requests']}")
    print(f"Files written to {OUT}")


if __name__ == "__main__":
    main()
