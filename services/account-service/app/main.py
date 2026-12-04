"""account-service: open account, view balance, list accounts.
Owns the `accounts` database (account-db) and is the single owner of balances.
Balance changes happen only through the internal, idempotent balance-operations endpoint
used by transaction-service, so a transfer debits and credits atomically in ONE local
database transaction."""
import json
import os
import secrets
import uuid
from decimal import Decimal
from typing import Literal, Optional

from fastapi import Depends
from pydantic import BaseModel, Field
from sqlalchemy import Column, DateTime, MetaData, Numeric, String, Table, Text, insert, or_, select, update
from sqlalchemy.exc import IntegrityError

from app.common import (
    ApiError, CurrentUser, call_service, create_app, db_ping, get_current_user, health_response,
    init_db, log_event, make_engine, require_internal, utcnow,
)

DATABASE_URL = os.environ["DATABASE_URL"]
CUSTOMER_SERVICE_URL = os.getenv("CUSTOMER_SERVICE_URL", "http://customer-service:8000")
ACCOUNT_PREFIX = os.getenv("ACCOUNT_NUMBER_PREFIX", "ATB")

engine = make_engine(DATABASE_URL)
metadata = MetaData()
accounts = Table(
    "accounts", metadata,
    Column("id", String(36), primary_key=True),
    Column("account_number", String(20), unique=True, nullable=False, index=True),
    Column("user_id", String(36), nullable=False, index=True),
    Column("customer_id", String(36), nullable=False),
    Column("account_type", String(10), nullable=False),
    Column("currency", String(3), nullable=False, default="INR"),
    Column("balance", Numeric(18, 2), nullable=False, default=0),
    Column("status", String(10), nullable=False, default="ACTIVE"),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)
# Idempotency at the balance level: an operation id can be applied only once.
applied_operations = Table(
    "applied_operations", metadata,
    Column("operation_id", String(80), primary_key=True),
    Column("kind", String(10), nullable=False),
    Column("result", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
)

app = create_app("account-service", "Accounts and balances")


class OpenAccountRequest(BaseModel):
    account_type: Literal["SAVINGS", "CURRENT"]


class BalanceOperation(BaseModel):
    operation_id: str = Field(min_length=8, max_length=80)
    kind: Literal["CREDIT", "DEBIT", "TRANSFER"]
    account_id: str
    to_account_id: Optional[str] = None
    amount: Decimal = Field(gt=0, max_digits=14, decimal_places=2)


def _public(row) -> dict:
    return {
        "id": row["id"], "account_number": row["account_number"], "account_type": row["account_type"],
        "currency": row["currency"], "balance": str(row["balance"]), "status": row["status"],
        "customer_id": row["customer_id"], "created_at": row["created_at"],
    }


def _find(conn, id_or_number: str, lock: bool = False):
    stmt = select(accounts).where(or_(accounts.c.id == id_or_number, accounts.c.account_number == id_or_number))
    if lock:
        stmt = stmt.with_for_update()
    return conn.execute(stmt).mappings().first()


@app.on_event("startup")
def startup() -> None:
    init_db(metadata, engine)


@app.get("/health")
def health():
    return health_response({"database": db_ping(engine)})


@app.post("/accounts", status_code=201)
def open_account(body: OpenAccountRequest, user: CurrentUser = Depends(get_current_user)):
    # synchronous REST call (with timeout) to customer-service to confirm profile + KYC
    customer = call_service("GET", f"{CUSTOMER_SERVICE_URL}/internal/customers/by-user/{user.user_id}", internal=True)
    if customer["kyc_status"] != "VERIFIED":
        raise ApiError(422, "KYC_NOT_VERIFIED", f"KYC status is {customer['kyc_status']}; an account can be opened only after KYC verification")
    now = utcnow()
    for _ in range(5):
        number = ACCOUNT_PREFIX + "".join(secrets.choice("0123456789") for _ in range(10))
        try:
            with engine.begin() as conn:
                acc_id = str(uuid.uuid4())
                conn.execute(insert(accounts).values(
                    id=acc_id, account_number=number, user_id=user.user_id, customer_id=customer["id"],
                    account_type=body.account_type, currency="INR", balance=Decimal("0.00"), status="ACTIVE",
                    created_at=now, updated_at=now))
                row = _find(conn, acc_id)
            log_event("account_opened", account_id=acc_id, user_id=user.user_id, account_type=body.account_type)
            return _public(row)
        except IntegrityError:
            continue  # account-number collision: try another
    raise ApiError(500, "ACCOUNT_NUMBER_GENERATION_FAILED", "Could not generate a unique account number")


@app.get("/accounts")
def list_accounts(user: CurrentUser = Depends(get_current_user)):
    with engine.connect() as conn:
        rows = conn.execute(select(accounts).where(accounts.c.user_id == user.user_id)
                            .order_by(accounts.c.created_at)).mappings().all()
    return {"items": [_public(r) for r in rows], "count": len(rows)}


@app.get("/accounts/{account_ref}")
def get_account(account_ref: str, user: CurrentUser = Depends(get_current_user)):
    with engine.connect() as conn:
        row = _find(conn, account_ref)
    if not row:
        raise ApiError(404, "ACCOUNT_NOT_FOUND", "Account not found")
    if row["user_id"] != user.user_id and not user.is_admin:
        log_event("access_denied", account_id=row["id"], requested_by=user.user_id)
        raise ApiError(403, "FORBIDDEN", "You do not have access to this account")
    return _public(row)


# ----------------------------------------------------------------- internal (not routed by gateway)
@app.get("/internal/accounts/{account_ref}", dependencies=[Depends(require_internal)])
def internal_get(account_ref: str):
    with engine.connect() as conn:
        row = _find(conn, account_ref)
    if not row:
        raise ApiError(404, "ACCOUNT_NOT_FOUND", f"Account {account_ref} not found")
    return {**_public(row), "user_id": row["user_id"]}


@app.post("/internal/balance-operations", dependencies=[Depends(require_internal)])
def balance_operation(op: BalanceOperation):
    """Apply CREDIT / DEBIT / TRANSFER atomically and idempotently.
    Rows are locked in a consistent order (by id) so concurrent transfers cannot deadlock."""
    with engine.begin() as conn:
        prior = conn.execute(select(applied_operations).where(applied_operations.c.operation_id == op.operation_id)).mappings().first()
        if prior:
            log_event("balance_operation_replayed", operation_id=op.operation_id)
            return {**json.loads(prior["result"]), "replayed": True}

        ids = [op.account_id] + ([op.to_account_id] if op.kind == "TRANSFER" else [])
        locked = {}
        for ref in sorted(ids):
            row = _find(conn, ref, lock=True)
            if not row:
                raise ApiError(404, "ACCOUNT_NOT_FOUND", f"Account {ref} not found")
            if row["status"] != "ACTIVE":
                raise ApiError(422, "ACCOUNT_INACTIVE", f"Account {row['account_number']} is not active")
            locked[ref] = row
        src = locked[op.account_id]
        result = {"operation_id": op.operation_id, "kind": op.kind, "amount": str(op.amount)}
        now = utcnow()

        if op.kind == "CREDIT":
            new_src = src["balance"] + op.amount
        else:
            if src["balance"] < op.amount:
                raise ApiError(422, "INSUFFICIENT_FUNDS",
                               f"Insufficient funds: available balance is {src['balance']} INR, requested {op.amount} INR")
            new_src = src["balance"] - op.amount
        conn.execute(update(accounts).where(accounts.c.id == src["id"]).values(balance=new_src, updated_at=now))
        result["account"] = {"id": src["id"], "account_number": src["account_number"], "user_id": src["user_id"], "balance_after": str(new_src)}

        if op.kind == "TRANSFER":
            dst = locked[op.to_account_id]
            if dst["id"] == src["id"]:
                raise ApiError(422, "SAME_ACCOUNT", "Source and destination accounts must be different")
            new_dst = dst["balance"] + op.amount
            conn.execute(update(accounts).where(accounts.c.id == dst["id"]).values(balance=new_dst, updated_at=now))
            result["to_account"] = {"id": dst["id"], "account_number": dst["account_number"], "user_id": dst["user_id"], "balance_after": str(new_dst)}

        conn.execute(insert(applied_operations).values(operation_id=op.operation_id, kind=op.kind,
                                                       result=json.dumps(result), created_at=now))
    log_event("balance_operation_applied", operation_id=op.operation_id, kind=op.kind)
    return {**result, "replayed": False}
