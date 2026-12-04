"""Function (tool) calling for the transaction-explanation use case.

The model never sees raw data up front: it must REQUEST get_recent_transactions(account_id).
The service then
  1. validates the arguments (JSON schema-like checks),
  2. verifies that the account belongs to the authenticated caller (ownership check), and
  3. calls account/transaction services WITH THE CALLER'S OWN JWT, so the owning services enforce
     authorisation a second time. Another customer's data can never be returned (no leakage)."""
from __future__ import annotations

import json
import logging
from typing import Any

from app.common import ApiError, CurrentUser, call_service, log_event
from app.config import Settings

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "list_my_accounts",
            "description": "List the authenticated customer's own bank accounts (id, account number, type, balance). "
                           "Use this first when the customer has not said which account they mean.",
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_recent_transactions",
            "description": "Get the most recent transactions (newest first, with running balance) for ONE of the "
                           "authenticated customer's own accounts.",
            "parameters": {
                "type": "object",
                "properties": {
                    "account_id": {"type": "string", "description": "Account id or account number (e.g. ATB1234567890)"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 20, "description": "Number of transactions, default 5"},
                },
                "required": ["account_id"],
                "additionalProperties": False,
            },
        },
    },
]


class ToolExecutor:
    def __init__(self, settings: Settings, user: CurrentUser):
        self.s = settings
        self.user = user
        self._accounts: list[dict] | None = None
        self.trace: list[dict] = []

    def _my_accounts(self) -> list[dict]:
        if self._accounts is None:
            res = call_service("GET", f"{self.s.account_service_url}/accounts", token=self.user.token)
            self._accounts = res.get("items", [])
        return self._accounts

    def execute(self, name: str, raw_args: str) -> dict[str, Any]:
        entry: dict[str, Any] = {"tool": name, "arguments": None, "status": "ok"}
        try:
            args = json.loads(raw_args or "{}")
            if not isinstance(args, dict):
                raise ValueError("arguments must be an object")
            entry["arguments"] = args
            if name == "list_my_accounts":
                result = {"accounts": [{"account_id": a["id"], "account_number": a["account_number"],
                                        "account_type": a["account_type"], "balance": a["balance"], "currency": a["currency"]}
                                       for a in self._my_accounts()]}
                entry["rows_returned"] = len(result["accounts"])
            elif name == "get_recent_transactions":
                ref = str(args.get("account_id", "")).strip()
                limit = int(args.get("limit", 5))
                if not ref:
                    raise ValueError("account_id is required")
                limit = max(1, min(limit, 20))
                owned = {a["id"]: a for a in self._my_accounts()} | {a["account_number"]: a for a in self._my_accounts()}
                if ref not in owned:
                    entry["status"] = "denied"
                    log_event("tool_ownership_denied", logging.WARNING, tool=name, requested_account=ref, user_id=self.user.user_id)
                    result = {"error": "ACCESS_DENIED", "message": "This account does not belong to the authenticated customer."}
                else:
                    acc = owned[ref]
                    stmt = call_service("GET", f"{self.s.transaction_service_url}/accounts/{acc['id']}/statement",
                                        token=self.user.token, params={"limit": limit})
                    result = {"account_number": acc["account_number"], "account_type": acc["account_type"],
                              "currency": "INR", "current_balance": acc["balance"],
                              "transactions": [{"date": str(e["date"])[:19], "type": e["type"], "amount": e["amount"],
                                                "running_balance": e["running_balance"],
                                                "counterparty_account": e["counterparty_account"],
                                                "description": e["description"]} for e in stmt["entries"]]}
                    entry["rows_returned"] = len(result["transactions"])
            else:
                entry["status"] = "unknown_tool"
                result = {"error": "UNKNOWN_TOOL", "message": f"Tool {name} is not available"}
        except (ValueError, TypeError) as exc:
            entry["status"] = "invalid_arguments"
            result = {"error": "INVALID_ARGUMENTS", "message": str(exc)[:200]}
        except ApiError as exc:
            entry["status"] = f"error:{exc.code}"
            result = {"error": exc.code, "message": exc.message}
        log_event("tool_call", tool=name, status=entry["status"], rows=entry.get("rows_returned"))
        self.trace.append(entry)
        return result
