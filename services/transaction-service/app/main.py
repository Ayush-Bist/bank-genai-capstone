"""transaction-service: deposit, withdraw, transfer (idempotent), statement.
Owns the `transactions` database (transaction-db): operation requests (idempotency keys),
ledger entries (with running balance) and a transactional OUTBOX for events.

Transfer flow
  1. request_id is the idempotency key. A repeat with the same request_id returns the stored
     result (HTTP 200, "idempotent_replay": true) - it never debits twice.
  2. Ownership of the source account is verified with account-service (REST + timeout).
  3. account-service applies debit+credit in ONE local DB transaction (atomic), and is itself
     idempotent on operation_id = request_id, so even a retry after a lost response is safe.
  4. Ledger rows + operation status + outbox event are committed in ONE transaction here.
  5. A background relay publishes outbox events to RabbitMQ (transfer.completed) - the API never
     waits for notification-service, and events survive a broker outage.
"""
import hashlib
import json
import os
import threading
import time
import uuid
from datetime import date, datetime, time as dtime, timezone
from decimal import Decimal
from typing import Optional

from fastapi import Depends, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Column, DateTime, Integer, MetaData, Numeric, String, Table, Text, insert, select, update
from sqlalchemy.exc import IntegrityError

from app.common import (
    ApiError, CurrentUser, call_service, correlation_id_var, create_app, db_ping, get_current_user,
    health_response, init_db, log_event, make_engine, publish_event, utcnow,
)

DATABASE_URL = os.environ["DATABASE_URL"]
ACCOUNT_SERVICE_URL = os.getenv("ACCOUNT_SERVICE_URL", "http://account-service:8000")
OUTBOX_POLL_SECONDS = float(os.getenv("OUTBOX_POLL_SECONDS", "2"))

engine = make_engine(DATABASE_URL)
metadata = MetaData()
operations = Table(
    "operations", metadata,
    Column("request_id", String(80), primary_key=True),
    Column("user_id", String(36), nullable=False, index=True),
    Column("kind", String(12), nullable=False),
    Column("payload_hash", String(64), nullable=False),
    Column("status", String(12), nullable=False),          # PENDING | COMPLETED | FAILED | RETRYABLE
    Column("http_status", Integer),
    Column("response", Text),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)
ledger = Table(
    "ledger_entries", metadata,
    Column("id", String(36), primary_key=True),
    Column("request_id", String(80), nullable=False, index=True),
    Column("account_id", String(36), nullable=False, index=True),
    Column("account_number", String(20), nullable=False),
    Column("user_id", String(36), nullable=False),
    Column("entry_type", String(20), nullable=False),  # DEPOSIT | WITHDRAWAL | TRANSFER_DEBIT | TRANSFER_CREDIT
    Column("direction", String(6), nullable=False),    # CREDIT | DEBIT
    Column("amount", Numeric(18, 2), nullable=False),
    Column("balance_after", Numeric(18, 2), nullable=False),
    Column("counterparty_account", String(20)),
    Column("description", String(200)),
    Column("created_at", DateTime(timezone=True), nullable=False, index=True),
)
outbox = Table(
    "outbox", metadata,
    Column("id", String(36), primary_key=True),
    Column("routing_key", String(60), nullable=False),
    Column("payload", Text, nullable=False),
    Column("correlation_id", String(80)),
    Column("attempts", Integer, nullable=False, default=0),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("published_at", DateTime(timezone=True), index=True),
)

app = create_app("transaction-service", "Deposits, withdrawals, idempotent transfers and statements")
_relay_state = {"last_run": None, "last_error": None}


class _Body(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    amount: Decimal = Field(gt=0, le=Decimal("10000000"), max_digits=14, decimal_places=2)
    description: Optional[str] = Field(default=None, max_length=200)


class DepositWithdrawRequest(_Body):
    account_id: str = Field(alias="accountId")
    request_id: Optional[str] = Field(default=None, alias="requestId", min_length=8, max_length=80)


class TransferRequest(_Body):
    request_id: str = Field(alias="requestId", min_length=8, max_length=80)
    from_account_id: str = Field(alias="fromAccountId")
    to_account_id: str = Field(alias="toAccountId")


def _hash(obj: dict) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()


def _get_account(ref: str) -> dict:
    return call_service("GET", f"{ACCOUNT_SERVICE_URL}/internal/accounts/{ref}", internal=True)


def _claim(request_id: str, user: CurrentUser, kind: str, payload_hash: str) -> Optional[JSONResponse]:
    """Insert the idempotency record, or return the stored response for a replay."""
    now = utcnow()
    try:
        with engine.begin() as conn:
            conn.execute(insert(operations).values(request_id=request_id, user_id=user.user_id, kind=kind,
                                                   payload_hash=payload_hash, status="PENDING", created_at=now, updated_at=now))
        return None
    except IntegrityError:
        pass
    with engine.begin() as conn:
        row = conn.execute(select(operations).where(operations.c.request_id == request_id).with_for_update()).mappings().first()
        if row["user_id"] != user.user_id or row["kind"] != kind or row["payload_hash"] != payload_hash:
            raise ApiError(409, "IDEMPOTENCY_KEY_REUSED", "This requestId was already used for a different request")
        if row["status"] == "PENDING":
            raise ApiError(409, "REQUEST_IN_PROGRESS", "A request with this requestId is still being processed")
        if row["status"] == "RETRYABLE":  # previous attempt hit a transient error: allow a safe retry
            conn.execute(update(operations).where(operations.c.request_id == request_id).values(status="PENDING", updated_at=now))
            return None
    log_event("idempotent_replay", request_id=request_id, status=row["status"])
    body = json.loads(row["response"])
    if row["status"] == "COMPLETED":
        body["idempotent_replay"] = True
    return JSONResponse(body, status_code=200 if row["status"] == "COMPLETED" else row["http_status"],
                        headers={"Idempotent-Replay": "true"})


def _fail(request_id: str, exc: ApiError) -> None:
    retryable = exc.status in (502, 503, 504)
    body = {"error": {"status": exc.status, "code": exc.code, "message": exc.message,
                      "correlation_id": correlation_id_var.get(), "service": "transaction-service"}}
    with engine.begin() as conn:
        conn.execute(update(operations).where(operations.c.request_id == request_id).values(
            status="RETRYABLE" if retryable else "FAILED", http_status=exc.status, response=json.dumps(body), updated_at=utcnow()))


def _complete(request_id: str, response: dict, entries: list[dict], event: Optional[dict]) -> None:
    with engine.begin() as conn:  # ledger + status + outbox in ONE local transaction
        for e in entries:
            conn.execute(insert(ledger).values(id=str(uuid.uuid4()), request_id=request_id, created_at=utcnow(), **e))
        conn.execute(update(operations).where(operations.c.request_id == request_id).values(
            status="COMPLETED", http_status=201, response=json.dumps(response, default=str), updated_at=utcnow()))
        if event:
            conn.execute(insert(outbox).values(id=event["event_id"], routing_key=event["event_type"],
                                               payload=json.dumps(event, default=str), correlation_id=correlation_id_var.get(),
                                               attempts=0, created_at=utcnow()))


def _single(kind: str, body: DepositWithdrawRequest, user: CurrentUser):
    request_id = body.request_id or f"{kind.lower()}-{uuid.uuid4()}"
    replay = _claim(request_id, user, kind, _hash({"a": body.account_id, "m": str(body.amount), "k": kind}))
    if replay:
        return replay
    try:
        acc = _get_account(body.account_id)
        if acc["user_id"] != user.user_id:
            raise ApiError(403, "FORBIDDEN", "You do not have access to this account")
        res = call_service("POST", f"{ACCOUNT_SERVICE_URL}/internal/balance-operations", internal=True, json_body={
            "operation_id": request_id, "kind": "CREDIT" if kind == "DEPOSIT" else "DEBIT",
            "account_id": acc["id"], "amount": str(body.amount)})
    except ApiError as exc:
        _fail(request_id, exc)
        raise
    response = {"request_id": request_id, "type": kind, "status": "COMPLETED", "account_id": acc["id"],
                "account_number": acc["account_number"], "amount": str(body.amount), "currency": "INR",
                "balance_after": res["account"]["balance_after"], "completed_at": utcnow().isoformat(),
                "idempotent_replay": False}
    _complete(request_id, response, [{
        "account_id": acc["id"], "account_number": acc["account_number"], "user_id": acc["user_id"],
        "entry_type": "DEPOSIT" if kind == "DEPOSIT" else "WITHDRAWAL", "direction": "CREDIT" if kind == "DEPOSIT" else "DEBIT",
        "amount": body.amount, "balance_after": Decimal(res["account"]["balance_after"]), "counterparty_account": None,
        "description": body.description or kind.title()}], None)
    log_event("transaction_completed", request_id=request_id, kind=kind)
    return JSONResponse(response, status_code=201)


@app.on_event("startup")
def startup() -> None:
    init_db(metadata, engine)
    threading.Thread(target=_outbox_relay, daemon=True, name="outbox-relay").start()


@app.get("/health")
def health():
    db = db_ping(engine)
    pending = None
    if db == "ok":
        with engine.connect() as conn:
            pending = len(conn.execute(select(outbox.c.id).where(outbox.c.published_at.is_(None)).limit(1000)).all())
    return health_response({"database": db,
                            "outbox_relay": "ok" if not _relay_state["last_error"] else f"error: {_relay_state['last_error']}",
                            "outbox_pending": "ok" if pending is not None and pending < 100 else f"{pending} pending"})


@app.post("/transactions/deposit", status_code=201)
def deposit(body: DepositWithdrawRequest, user: CurrentUser = Depends(get_current_user)):
    return _single("DEPOSIT", body, user)


@app.post("/transactions/withdraw", status_code=201)
def withdraw(body: DepositWithdrawRequest, user: CurrentUser = Depends(get_current_user)):
    return _single("WITHDRAWAL", body, user)


@app.post("/transactions/transfer", status_code=201)
def transfer(body: TransferRequest, user: CurrentUser = Depends(get_current_user)):
    replay = _claim(body.request_id, user, "TRANSFER",
                    _hash({"f": body.from_account_id, "t": body.to_account_id, "m": str(body.amount)}))
    if replay:
        return replay
    try:
        src = _get_account(body.from_account_id)
        if src["user_id"] != user.user_id:
            raise ApiError(403, "FORBIDDEN", "You can only transfer from your own account")
        dst = _get_account(body.to_account_id)
        if dst["id"] == src["id"]:
            raise ApiError(422, "SAME_ACCOUNT", "Source and destination accounts must be different")
        res = call_service("POST", f"{ACCOUNT_SERVICE_URL}/internal/balance-operations", internal=True, json_body={
            "operation_id": body.request_id, "kind": "TRANSFER", "account_id": src["id"],
            "to_account_id": dst["id"], "amount": str(body.amount)})
    except ApiError as exc:
        _fail(body.request_id, exc)
        raise
    completed_at = utcnow().isoformat()
    response = {"request_id": body.request_id, "type": "TRANSFER", "status": "COMPLETED",
                "from_account": src["account_number"], "to_account": dst["account_number"],
                "amount": str(body.amount), "currency": "INR",
                "from_balance_after": res["account"]["balance_after"], "completed_at": completed_at,
                "idempotent_replay": False}
    desc = body.description or "Fund transfer"
    event = {"event_id": str(uuid.uuid4()), "event_type": "transfer.completed", "request_id": body.request_id,
             "from_account": src["account_number"], "to_account": dst["account_number"],
             "from_user_id": src["user_id"], "to_user_id": dst["user_id"], "amount": str(body.amount),
             "currency": "INR", "completed_at": completed_at, "correlation_id": correlation_id_var.get()}
    _complete(body.request_id, response, [
        {"account_id": src["id"], "account_number": src["account_number"], "user_id": src["user_id"],
         "entry_type": "TRANSFER_DEBIT", "direction": "DEBIT", "amount": body.amount,
         "balance_after": Decimal(res["account"]["balance_after"]), "counterparty_account": dst["account_number"], "description": desc},
        {"account_id": dst["id"], "account_number": dst["account_number"], "user_id": dst["user_id"],
         "entry_type": "TRANSFER_CREDIT", "direction": "CREDIT", "amount": body.amount,
         "balance_after": Decimal(res["to_account"]["balance_after"]), "counterparty_account": src["account_number"], "description": desc},
    ], event)
    log_event("transfer_completed", request_id=body.request_id, event_id=event["event_id"])
    return JSONResponse(response, status_code=201)


@app.get("/transactions/{request_id}")
def get_operation(request_id: str, user: CurrentUser = Depends(get_current_user)):
    with engine.connect() as conn:
        row = conn.execute(select(operations).where(operations.c.request_id == request_id)).mappings().first()
    if not row:
        raise ApiError(404, "NOT_FOUND", "Transaction request not found")
    if row["user_id"] != user.user_id and not user.is_admin:
        raise ApiError(403, "FORBIDDEN", "You do not have access to this transaction")
    return {"request_id": row["request_id"], "kind": row["kind"], "status": row["status"],
            "result": json.loads(row["response"]) if row["response"] else None, "created_at": row["created_at"]}


@app.get("/accounts/{account_ref}/statement")
def statement(account_ref: str, user: CurrentUser = Depends(get_current_user),
              from_date: Optional[date] = Query(default=None, alias="from"),
              to_date: Optional[date] = Query(default=None, alias="to"),
              limit: int = Query(default=100, ge=1, le=500)):
    acc = _get_account(account_ref)
    if acc["user_id"] != user.user_id and not user.is_admin:
        log_event("access_denied", account_id=acc["id"], requested_by=user.user_id)
        raise ApiError(403, "FORBIDDEN", "You do not have access to this account")
    if from_date and to_date and from_date > to_date:
        raise ApiError(400, "INVALID_DATE_RANGE", "'from' must be on or before 'to'")
    stmt = select(ledger).where(ledger.c.account_id == acc["id"])
    if from_date:
        stmt = stmt.where(ledger.c.created_at >= datetime.combine(from_date, dtime.min, tzinfo=timezone.utc))
    if to_date:
        stmt = stmt.where(ledger.c.created_at <= datetime.combine(to_date, dtime.max, tzinfo=timezone.utc))
    stmt = stmt.order_by(ledger.c.created_at.desc()).limit(limit)  # newest first
    with engine.connect() as conn:
        rows = conn.execute(stmt).mappings().all()
    entries = [{
        "date": r["created_at"], "request_id": r["request_id"], "type": r["entry_type"], "direction": r["direction"],
        "amount": str(r["amount"] if r["direction"] == "CREDIT" else -r["amount"]),
        "running_balance": str(r["balance_after"]), "counterparty_account": r["counterparty_account"],
        "description": r["description"]} for r in rows]
    return {"account_id": acc["id"], "account_number": acc["account_number"], "currency": "INR",
            "current_balance": acc["balance"], "from": from_date, "to": to_date, "count": len(entries),
            "entries": entries}


# ----------------------------------------------------------------- outbox relay
def _outbox_relay() -> None:
    while True:
        try:
            with engine.connect() as conn:
                rows = conn.execute(select(outbox).where(outbox.c.published_at.is_(None))
                                    .order_by(outbox.c.created_at).limit(50)).mappings().all()
            for r in rows:
                token = correlation_id_var.set(r["correlation_id"] or "-")
                try:
                    publish_event(r["routing_key"], json.loads(r["payload"]), r["correlation_id"])
                    with engine.begin() as conn:
                        conn.execute(update(outbox).where(outbox.c.id == r["id"]).values(published_at=utcnow(), attempts=r["attempts"] + 1))
                except Exception as exc:
                    with engine.begin() as conn:
                        conn.execute(update(outbox).where(outbox.c.id == r["id"]).values(attempts=r["attempts"] + 1))
                    raise exc
                finally:
                    correlation_id_var.reset(token)
            _relay_state.update(last_run=utcnow().isoformat(), last_error=None)
        except Exception as exc:
            _relay_state["last_error"] = str(exc)[:120]
            log_event("outbox_publish_failed", error=str(exc)[:200])
            time.sleep(OUTBOX_POLL_SECONDS * 3)
        time.sleep(OUTBOX_POLL_SECONDS)
