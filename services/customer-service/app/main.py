"""customer-service: customer profile and KYC status. Owns the `customers` database (customer-db)."""
import os
import uuid
from datetime import date
from typing import Literal, Optional

from fastapi import Depends
from pydantic import BaseModel, Field
from sqlalchemy import Column, Date, DateTime, MetaData, String, Table, insert, select, update

from app.common import (
    ApiError, CurrentUser, create_app, db_ping, get_current_user, health_response, init_db,
    log_event, make_engine, require_admin, require_internal, utcnow,
)

DATABASE_URL = os.environ["DATABASE_URL"]
KYC_AUTO_VERIFY = os.getenv("KYC_AUTO_VERIFY", "true").lower() == "true"

engine = make_engine(DATABASE_URL)
metadata = MetaData()
customers = Table(
    "customers", metadata,
    Column("id", String(36), primary_key=True),
    Column("user_id", String(36), unique=True, nullable=False, index=True),
    Column("full_name", String(200), nullable=False),
    Column("email", String(255), nullable=False),
    Column("phone", String(20)),
    Column("date_of_birth", Date),
    Column("address", String(500)),
    Column("id_document_type", String(30)),
    Column("id_document_last4", String(4)),   # never store the full ID number
    Column("kyc_status", String(20), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)

app = create_app("customer-service", "Customer profile and KYC status")


class CustomerCreate(BaseModel):
    full_name: str = Field(min_length=2, max_length=200)
    phone: Optional[str] = Field(default=None, pattern=r"^\+?[0-9 \-]{7,20}$")
    date_of_birth: Optional[date] = None
    address: Optional[str] = Field(default=None, max_length=500)
    id_document_type: Optional[Literal["PAN", "AADHAAR", "PASSPORT", "VOTER_ID"]] = None
    id_document_number: Optional[str] = Field(default=None, min_length=4, max_length=20)


class CustomerUpdate(BaseModel):
    phone: Optional[str] = Field(default=None, pattern=r"^\+?[0-9 \-]{7,20}$")
    address: Optional[str] = Field(default=None, max_length=500)


class KycUpdate(BaseModel):
    kyc_status: Literal["PENDING", "VERIFIED", "REJECTED"]


def _public(row) -> dict:
    return {k: row[k] for k in ("id", "user_id", "full_name", "email", "phone", "date_of_birth", "address",
                                "id_document_type", "id_document_last4", "kyc_status", "created_at", "updated_at")}


@app.on_event("startup")
def startup() -> None:
    init_db(metadata, engine)


@app.get("/health")
def health():
    return health_response({"database": db_ping(engine)})


@app.post("/customers", status_code=201)
def create_profile(body: CustomerCreate, user: CurrentUser = Depends(get_current_user)):
    with engine.begin() as conn:
        if conn.execute(select(customers.c.id).where(customers.c.user_id == user.user_id)).first():
            raise ApiError(409, "PROFILE_EXISTS", "A customer profile already exists for this user")
        # Simulated KYC: a profile with an identity document is auto-verified in this prototype.
        kyc = "VERIFIED" if (KYC_AUTO_VERIFY and body.id_document_number) else "PENDING"
        now = utcnow()
        cid = str(uuid.uuid4())
        conn.execute(insert(customers).values(
            id=cid, user_id=user.user_id, full_name=body.full_name, email=user.email, phone=body.phone,
            date_of_birth=body.date_of_birth, address=body.address, id_document_type=body.id_document_type,
            id_document_last4=(body.id_document_number[-4:] if body.id_document_number else None),
            kyc_status=kyc, created_at=now, updated_at=now))
        row = conn.execute(select(customers).where(customers.c.id == cid)).mappings().first()
    log_event("customer_created", customer_id=cid, user_id=user.user_id, kyc_status=kyc)
    return _public(row)


@app.get("/customers/me")
def my_profile(user: CurrentUser = Depends(get_current_user)):
    with engine.connect() as conn:
        row = conn.execute(select(customers).where(customers.c.user_id == user.user_id)).mappings().first()
    if not row:
        raise ApiError(404, "PROFILE_NOT_FOUND", "Create your customer profile first (POST /customers)")
    return _public(row)


@app.put("/customers/me")
def update_profile(body: CustomerUpdate, user: CurrentUser = Depends(get_current_user)):
    values = {k: v for k, v in body.model_dump().items() if v is not None}
    if not values:
        raise ApiError(400, "NOTHING_TO_UPDATE", "Provide phone and/or address")
    with engine.begin() as conn:
        res = conn.execute(update(customers).where(customers.c.user_id == user.user_id).values(**values, updated_at=utcnow()))
        if res.rowcount == 0:
            raise ApiError(404, "PROFILE_NOT_FOUND", "Customer profile not found")
        row = conn.execute(select(customers).where(customers.c.user_id == user.user_id)).mappings().first()
    return _public(row)


@app.get("/customers")
def list_customers(_: CurrentUser = Depends(require_admin)):
    with engine.connect() as conn:
        rows = conn.execute(select(customers).order_by(customers.c.created_at.desc())).mappings().all()
    return {"items": [_public(r) for r in rows], "count": len(rows)}


@app.patch("/customers/{customer_id}/kyc")
def set_kyc(customer_id: str, body: KycUpdate, admin: CurrentUser = Depends(require_admin)):
    with engine.begin() as conn:
        res = conn.execute(update(customers).where(customers.c.id == customer_id)
                           .values(kyc_status=body.kyc_status, updated_at=utcnow()))
        if res.rowcount == 0:
            raise ApiError(404, "CUSTOMER_NOT_FOUND", "Customer not found")
        row = conn.execute(select(customers).where(customers.c.id == customer_id)).mappings().first()
    log_event("kyc_updated", customer_id=customer_id, kyc_status=body.kyc_status, by=admin.user_id)
    return _public(row)


# ----------------------------------------------------------------- internal (not routed by gateway)
@app.get("/internal/customers/by-user/{user_id}", dependencies=[Depends(require_internal)])
def by_user(user_id: str):
    with engine.connect() as conn:
        row = conn.execute(select(customers).where(customers.c.user_id == user_id)).mappings().first()
    if not row:
        raise ApiError(404, "PROFILE_NOT_FOUND", "Customer profile not found - create it with POST /customers")
    return _public(row)
