"""Audit store for every AI request (SQLite in the ai-data volume + JSONL file).
Stores ONLY masked text - the unmasked question never reaches this module."""
from __future__ import annotations

import json
import os
import sqlite3
import threading
from datetime import datetime, timezone
from typing import Any, Optional

COLUMNS = [
    ("ts", "TEXT"), ("user_id", "TEXT"), ("role", "TEXT"), ("correlation_id", "TEXT"), ("endpoint", "TEXT"),
    ("request_type", "TEXT"), ("prompt_template", "TEXT"), ("prompt_version", "TEXT"), ("model_deployment", "TEXT"),
    ("embedding_deployment", "TEXT"), ("temperature", "REAL"), ("top_p", "REAL"), ("max_tokens", "INTEGER"),
    ("prompt_tokens", "INTEGER"), ("completion_tokens", "INTEGER"), ("total_tokens", "INTEGER"),
    ("embedding_tokens", "INTEGER"), ("estimated_cost_usd", "REAL"), ("latency_ms", "REAL"),
    ("retrieved_sources", "TEXT"), ("top_score", "REAL"), ("guardrail_outcome", "TEXT"), ("guardrail_checks", "TEXT"),
    ("pii_types", "TEXT"), ("masked_question", "TEXT"), ("response_type", "TEXT"), ("answer_preview", "TEXT"),
    ("confidence", "REAL"), ("escalated", "INTEGER"), ("escalation_reason", "TEXT"), ("tool_calls", "TEXT"),
    ("error_code", "TEXT"), ("experiment", "INTEGER"),
]


class AuditLog:
    def __init__(self, db_path: str, jsonl_path: str):
        self.db_path, self.jsonl_path = db_path, jsonl_path
        os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
        self._lock = threading.Lock()
        with self._conn() as c:
            cols = ", ".join(f"{n} {t}" for n, t in COLUMNS)
            c.execute(f"CREATE TABLE IF NOT EXISTS ai_audit (id INTEGER PRIMARY KEY AUTOINCREMENT, {cols})")
            c.execute("CREATE INDEX IF NOT EXISTS ix_audit_user ON ai_audit(user_id)")
            c.execute("CREATE INDEX IF NOT EXISTS ix_audit_ts ON ai_audit(ts)")

    def _conn(self):
        return sqlite3.connect(self.db_path, timeout=10)

    def write(self, record: dict[str, Any]) -> dict:
        rec = {n: record.get(n) for n, _ in COLUMNS}
        rec["ts"] = rec["ts"] or datetime.now(timezone.utc).isoformat()
        for key in ("retrieved_sources", "guardrail_checks", "pii_types", "tool_calls"):
            if rec[key] is not None and not isinstance(rec[key], str):
                rec[key] = json.dumps(rec[key], default=str)
        rec["escalated"] = int(bool(rec["escalated"]))
        rec["experiment"] = int(bool(rec["experiment"]))
        with self._lock:
            with self._conn() as c:
                c.execute(f"INSERT INTO ai_audit ({', '.join(rec)}) VALUES ({', '.join('?' * len(rec))})", list(rec.values()))
            try:
                with open(self.jsonl_path, "a", encoding="utf-8") as fh:
                    fh.write(json.dumps(rec, default=str) + "\n")
            except OSError:
                pass
        return rec

    def recent(self, limit: int = 50, user_id: Optional[str] = None, outcome: Optional[str] = None) -> list[dict]:
        sql, args = "SELECT * FROM ai_audit WHERE 1=1", []
        if user_id:
            sql += " AND user_id = ?"
            args.append(user_id)
        if outcome:
            sql += " AND guardrail_outcome = ?"
            args.append(outcome)
        sql += " ORDER BY id DESC LIMIT ?"
        args.append(limit)
        with self._conn() as c:
            c.row_factory = sqlite3.Row
            rows = [dict(r) for r in c.execute(sql, args).fetchall()]
        for r in rows:
            for key in ("retrieved_sources", "guardrail_checks", "pii_types", "tool_calls"):
                if r.get(key):
                    try:
                        r[key] = json.loads(r[key])
                    except ValueError:
                        pass
        return rows

    def usage_summary(self, include_experiments: bool = False) -> dict:
        where = "" if include_experiments else "WHERE experiment = 0"
        with self._conn() as c:
            c.row_factory = sqlite3.Row
            all_row = dict(c.execute(f"""SELECT COUNT(*) n, COALESCE(SUM(prompt_tokens),0) pt, COALESCE(SUM(completion_tokens),0) ct,
                   COALESCE(SUM(total_tokens),0) tt, COALESCE(SUM(embedding_tokens),0) et, COALESCE(SUM(estimated_cost_usd),0) cost,
                   COALESCE(AVG(latency_ms),0) lat FROM ai_audit {where}""").fetchone())
            llm_where = ("WHERE " if not where else where + " AND ") + "total_tokens > 0"
            llm_row = dict(c.execute(f"""SELECT COUNT(*) n, COALESCE(AVG(prompt_tokens),0) apt, COALESCE(AVG(completion_tokens),0) act,
                   COALESCE(AVG(estimated_cost_usd),0) acost FROM ai_audit {llm_where}""").fetchone())
            by_type = [dict(r) for r in c.execute(f"""SELECT response_type, COUNT(*) n, COALESCE(AVG(total_tokens),0) avg_tokens,
                   COALESCE(AVG(estimated_cost_usd),0) avg_cost FROM ai_audit {where} GROUP BY response_type""").fetchall()]
            outcomes = [dict(r) for r in c.execute(
                f"SELECT guardrail_outcome, COUNT(*) n FROM ai_audit {where} GROUP BY guardrail_outcome").fetchall()]
        n = all_row["n"] or 0
        return {
            "requests": n, "requests_that_called_llm": llm_row["n"],
            "tokens": {"prompt": all_row["pt"], "completion": all_row["ct"], "total": all_row["tt"], "embedding": all_row["et"]},
            "avg_prompt_tokens_per_llm_request": round(llm_row["apt"], 1),
            "avg_completion_tokens_per_llm_request": round(llm_row["act"], 1),
            "total_estimated_cost_usd": round(all_row["cost"], 6),
            "cost_per_1000_questions_usd_all_requests": round(all_row["cost"] / n * 1000, 4) if n else 0,
            "cost_per_1000_questions_usd_llm_answered": round(llm_row["acost"] * 1000, 4),
            "avg_latency_ms": round(all_row["lat"], 1), "by_response_type": by_type, "guardrail_outcomes": outcomes,
        }
