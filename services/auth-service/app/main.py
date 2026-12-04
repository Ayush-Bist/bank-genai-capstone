"""auth-service: registration, login, JWT issue/validation, roles (CUSTOMER, ADMIN).
Owns the `users` relational database (auth-db)."""
import os
import threading
import uuid
from datetime import timedelta

import bcrypt
import jwt
from fastapi import Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import Column, DateTime, MetaData, String, Table, insert, select

from app.common import (
    JWT_ALGORITHM, JWT_ISSUER, JWT_SECRET, ApiError, CurrentUser, create_app, db_ping,
    get_current_user, health_response, init_db, log_event, make_engine, publish_event,
    correlation_id_var, utcnow,
)

DATABASE_URL = os.environ["DATABASE_URL"]
TOKEN_TTL_MINUTES = int(os.getenv("JWT_TTL_MINUTES", "60"))
ADMIN_EMAIL = os.getenv("ADMIN_EMAIL", "")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")

engine = make_engine(DATABASE_URL)
metadata = MetaData()
users = Table(
    "users", metadata,
    Column("id", String(36), primary_key=True),
    Column("email", String(255), unique=True, nullable=False, index=True),
    Column("password_hash", String(100), nullable=False),
    Column("full_name", String(200), nullable=False),
    Column("role", String(20), nullable=False, default="CUSTOMER"),
    Column("created_at", DateTime(timezone=True), nullable=False),
)

app = create_app("auth-service", "Registration, login and JWT issue/validation")


EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"  # simple syntax check; allows internal domains such as .local


class RegisterRequest(BaseModel):
    email: str = Field(pattern=EMAIL_PATTERN, max_length=255)
    password: str = Field(min_length=8, max_length=128)
    full_name: str = Field(min_length=2, max_length=200)


class LoginRequest(BaseModel):
    email: str = Field(pattern=EMAIL_PATTERN, max_length=255)
    password: str = Field(min_length=1, max_length=128)


def _hash(pw: str) -> str:
    return bcrypt.hashpw(pw.encode(), bcrypt.gensalt(rounds=10)).decode()


def _verify(pw: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(pw.encode(), hashed.encode())
    except ValueError:
        return False


def _issue_token(user: dict) -> str:
    now = utcnow()
    claims = {
        "sub": user["id"], "email": user["email"], "role": user["role"], "name": user["full_name"],
        "iss": JWT_ISSUER, "iat": now, "exp": now + timedelta(minutes=TOKEN_TTL_MINUTES), "jti": str(uuid.uuid4()),
    }
    return jwt.encode(claims, JWT_SECRET, algorithm=JWT_ALGORITHM)


@app.on_event("startup")
def startup() -> None:
    init_db(metadata, engine)
    if ADMIN_EMAIL and ADMIN_PASSWORD:
        with engine.begin() as conn:
            exists = conn.execute(select(users.c.id).where(users.c.email == ADMIN_EMAIL.lower())).first()
            if not exists:
                conn.execute(insert(users).values(
                    id=str(uuid.uuid4()), email=ADMIN_EMAIL.lower(), password_hash=_hash(ADMIN_PASSWORD),
                    full_name="Bank Administrator", role="ADMIN", created_at=utcnow()))
                log_event("admin_seeded", email=ADMIN_EMAIL.lower())


@app.get("/health")
def health():
    return health_response({"database": db_ping(engine)})


@app.post("/auth/register", status_code=201)
def register(body: RegisterRequest):
    email = body.email.lower()
    with engine.begin() as conn:
        if conn.execute(select(users.c.id).where(users.c.email == email)).first():
            raise ApiError(409, "EMAIL_ALREADY_REGISTERED", "An account with this email already exists")
        user_id = str(uuid.uuid4())
        conn.execute(insert(users).values(id=user_id, email=email, password_hash=_hash(body.password),
                                          full_name=body.full_name, role="CUSTOMER", created_at=utcnow()))
    log_event("user_registered", user_id=user_id)
    return {"user_id": user_id, "email": email, "full_name": body.full_name, "role": "CUSTOMER"}


def _publish_login(user_id: str, email: str, cid: str) -> None:
    try:
        publish_event("user.login", {"event_id": str(uuid.uuid4()), "event_type": "user.login", "user_id": user_id,
                                     "email": email, "occurred_at": utcnow().isoformat(), "correlation_id": cid}, cid)
    except Exception as exc:  # login must never fail because the broker is down
        log_event("event_publish_failed", routing_key="user.login", error=str(exc)[:200])


@app.post("/auth/login")
def login(body: LoginRequest):
    with engine.connect() as conn:
        row = conn.execute(select(users).where(users.c.email == body.email.lower())).mappings().first()
    if not row or not _verify(body.password, row["password_hash"]):
        log_event("login_failed")
        raise ApiError(401, "INVALID_CREDENTIALS", "Email or password is incorrect")
    token = _issue_token(dict(row))
    log_event("login_success", user_id=row["id"], role=row["role"])
    # fire-and-forget event so the login response never waits for the broker
    threading.Thread(target=_publish_login, args=(row["id"], row["email"], correlation_id_var.get()), daemon=True).start()
    return {"access_token": token, "token_type": "Bearer", "expires_in": TOKEN_TTL_MINUTES * 60,
            "user_id": row["id"], "role": row["role"], "full_name": row["full_name"]}


@app.get("/auth/validate")
def validate(user: CurrentUser = Depends(get_current_user)):
    """Used by the api-gateway to validate a bearer token."""
    return {"valid": True, "user_id": user.user_id, "email": user.email, "role": user.role}


@app.get("/auth/me")
def me(user: CurrentUser = Depends(get_current_user)):
    with engine.connect() as conn:
        row = conn.execute(select(users.c.id, users.c.email, users.c.full_name, users.c.role, users.c.created_at)
                           .where(users.c.id == user.user_id)).mappings().first()
    if not row:
        raise ApiError(404, "USER_NOT_FOUND", "User not found")
    return dict(row)
