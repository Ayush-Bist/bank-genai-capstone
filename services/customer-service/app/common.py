"""
Shared platform helpers - VENDORED copy.

Every service keeps its own copy of this file in app/common.py so that each
service remains an independent codebase (no shared runtime library, no shared
database). If you change it, run scripts/sync_common.py (or copy it manually)
so all services stay consistent.

Provides:
  * JSON structured logging that always includes the correlation ID
  * Correlation-ID ASGI middleware (reads/creates X-Correlation-ID, echoes it back)
  * Structured JSON error responses for every error type
  * JWT verification helpers (defence in depth - the gateway validates too)
  * Internal service-to-service authentication (X-Internal-Key)
  * Outbound REST helper with timeouts + clear error mapping
  * Database engine helper with startup retry
  * RabbitMQ event publisher
"""
from __future__ import annotations

import contextvars
import json
import logging
import os
import sys
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Optional

import httpx
import jwt
from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

SERVICE_NAME = os.getenv("SERVICE_NAME", "service")
JWT_SECRET = os.getenv("JWT_SECRET", "")
JWT_ALGORITHM = "HS256"
JWT_ISSUER = "bank-auth-service"
INTERNAL_SERVICE_TOKEN = os.getenv("INTERNAL_SERVICE_TOKEN", "")
HTTP_TIMEOUT_SECONDS = float(os.getenv("HTTP_TIMEOUT_SECONDS", "5"))
RABBITMQ_URL = os.getenv("RABBITMQ_URL", "amqp://guest:guest@rabbitmq:5672/%2F")
EVENTS_EXCHANGE = os.getenv("EVENTS_EXCHANGE", "bank.events")

correlation_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("correlation_id", default="-")


# --------------------------------------------------------------------------- logging
class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "service": SERVICE_NAME,
            "correlation_id": correlation_id_var.get(),
            "logger": record.name,
            "msg": record.getMessage(),
        }
        extra = getattr(record, "extra_fields", None)
        if extra:
            payload.update(extra)
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def setup_logging() -> logging.Logger:
    root = logging.getLogger()
    root.handlers.clear()
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root.addHandler(handler)
    root.setLevel(os.getenv("LOG_LEVEL", "INFO"))
    # keep noisy libraries quiet
    for noisy in ("uvicorn.access", "httpx", "httpcore", "pika", "azure", "urllib3", "openai"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    return logging.getLogger(SERVICE_NAME)


log = logging.getLogger(SERVICE_NAME)


def log_event(msg: str, level: int = logging.INFO, **fields: Any) -> None:
    log.log(level, msg, extra={"extra_fields": fields})


# --------------------------------------------------------------------------- correlation id
class CorrelationIdMiddleware:
    """Pure ASGI middleware: every request gets a correlation ID that is logged
    by this service and propagated on every outbound call (see call_service)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
        cid = headers.get("x-correlation-id") or str(uuid.uuid4())
        token = correlation_id_var.set(cid)
        status_holder = {"code": 500}
        start = time.perf_counter()

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                status_holder["code"] = message["status"]
                message["headers"] = list(message.get("headers", [])) + [(b"x-correlation-id", cid.encode())]
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            if not scope.get("path", "").startswith("/health"):
                log_event(
                    "http_request",
                    method=scope.get("method"),
                    path=scope.get("path"),
                    status=status_holder["code"],
                    duration_ms=round((time.perf_counter() - start) * 1000, 1),
                )
            correlation_id_var.reset(token)


# --------------------------------------------------------------------------- errors
class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, details: Any = None, headers: Optional[dict] = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.details = details
        self.headers = headers or {}


_STATUS_CODES = {
    400: "BAD_REQUEST", 401: "UNAUTHORIZED", 403: "FORBIDDEN", 404: "NOT_FOUND",
    405: "METHOD_NOT_ALLOWED", 409: "CONFLICT", 413: "PAYLOAD_TOO_LARGE", 422: "UNPROCESSABLE",
    429: "RATE_LIMITED", 500: "INTERNAL_ERROR", 502: "BAD_GATEWAY", 503: "SERVICE_UNAVAILABLE",
    504: "UPSTREAM_TIMEOUT",
}


def error_body(status: int, code: str, message: str, details: Any = None) -> dict:
    return {
        "error": {
            "status": status,
            "code": code,
            "message": message,
            "details": details,
            "service": SERVICE_NAME,
            "correlation_id": correlation_id_var.get(),
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
    }


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _api_error(_: Request, exc: ApiError):
        if exc.status >= 500:
            log_event("api_error", logging.ERROR, code=exc.code, error=exc.message)
        return JSONResponse(error_body(exc.status, exc.code, exc.message, exc.details), status_code=exc.status, headers=exc.headers)

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(_: Request, exc: StarletteHTTPException):
        code = _STATUS_CODES.get(exc.status_code, "HTTP_ERROR")
        return JSONResponse(error_body(exc.status_code, code, str(exc.detail)), status_code=exc.status_code)

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_: Request, exc: RequestValidationError):
        details = [{"field": ".".join(str(p) for p in e.get("loc", [])), "message": e.get("msg")} for e in exc.errors()]
        return JSONResponse(error_body(422, "VALIDATION_ERROR", "Request validation failed", details), status_code=422)

    @app.exception_handler(Exception)
    async def _unhandled(_: Request, exc: Exception):
        log.exception("unhandled_error")
        return JSONResponse(error_body(500, "INTERNAL_ERROR", "An unexpected error occurred"), status_code=500)


def create_app(title: str, description: str = "") -> FastAPI:
    setup_logging()
    app = FastAPI(title=title, description=description, version="1.0.0")
    app.add_middleware(CorrelationIdMiddleware)
    install_error_handlers(app)
    return app


# --------------------------------------------------------------------------- auth
@dataclass
class CurrentUser:
    user_id: str
    email: str
    role: str
    token: str

    @property
    def is_admin(self) -> bool:
        return self.role == "ADMIN"


def decode_token(token: str) -> dict:
    if not JWT_SECRET:
        raise ApiError(500, "CONFIG_ERROR", "JWT_SECRET is not configured")
    try:
        return jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM], issuer=JWT_ISSUER)
    except jwt.ExpiredSignatureError:
        raise ApiError(401, "TOKEN_EXPIRED", "Access token has expired")
    except jwt.PyJWTError:
        raise ApiError(401, "INVALID_TOKEN", "Access token is invalid")


def get_current_user(request: Request) -> CurrentUser:
    auth = request.headers.get("authorization", "")
    if not auth.lower().startswith("bearer "):
        raise ApiError(401, "UNAUTHORIZED", "Missing bearer token", headers={"WWW-Authenticate": "Bearer"})
    token = auth[7:].strip()
    claims = decode_token(token)
    return CurrentUser(user_id=claims["sub"], email=claims.get("email", ""), role=claims.get("role", "CUSTOMER"), token=token)


def require_admin(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    if not user.is_admin:
        raise ApiError(403, "FORBIDDEN", "ADMIN role required")
    return user


def require_internal(request: Request) -> None:
    """Internal endpoints are never routed by the gateway and additionally require
    the shared internal service token."""
    if not INTERNAL_SERVICE_TOKEN or request.headers.get("x-internal-key") != INTERNAL_SERVICE_TOKEN:
        raise ApiError(403, "FORBIDDEN", "Internal endpoint")


# --------------------------------------------------------------------------- outbound REST
def call_service(
    method: str,
    url: str,
    *,
    token: Optional[str] = None,
    internal: bool = False,
    json_body: Any = None,
    params: Optional[dict] = None,
    timeout: Optional[float] = None,
) -> Any:
    """Synchronous REST call to another service with timeout, correlation-ID
    propagation and clear error mapping."""
    headers = {"X-Correlation-ID": correlation_id_var.get(), "Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if internal:
        headers["X-Internal-Key"] = INTERNAL_SERVICE_TOKEN
    target = url.split("/")[2] if "://" in url else url
    try:
        with httpx.Client(timeout=timeout or HTTP_TIMEOUT_SECONDS) as client:
            resp = client.request(method, url, json=json_body, params=params, headers=headers)
    except httpx.TimeoutException:
        log_event("upstream_timeout", logging.WARNING, target=target, url=url)
        raise ApiError(504, "UPSTREAM_TIMEOUT", f"Timed out calling {target}")
    except httpx.HTTPError as exc:
        log_event("upstream_unavailable", logging.WARNING, target=target, error=str(exc))
        raise ApiError(503, "UPSTREAM_UNAVAILABLE", f"Could not reach {target}")
    if resp.status_code >= 400:
        try:
            err = resp.json().get("error", {})
        except Exception:
            err = {}
        raise ApiError(resp.status_code, err.get("code", "UPSTREAM_ERROR"), err.get("message", f"{target} returned {resp.status_code}"), err.get("details"))
    if resp.status_code == 204 or not resp.content:
        return None
    return resp.json()


# --------------------------------------------------------------------------- database
def make_engine(url: str):
    from sqlalchemy import create_engine

    return create_engine(url, pool_pre_ping=True, pool_size=5, max_overflow=10, future=True)


def init_db(metadata, engine, attempts: int = 30, delay: float = 2.0) -> None:
    """Create tables, retrying while the database container starts."""
    last = None
    for i in range(attempts):
        try:
            metadata.create_all(engine)
            log_event("database_ready", attempt=i + 1)
            return
        except Exception as exc:  # pragma: no cover - startup path
            last = exc
            log_event("database_not_ready", logging.WARNING, attempt=i + 1, error=str(exc)[:200])
            time.sleep(delay)
    raise RuntimeError(f"Database not reachable: {last}")


def db_ping(engine) -> str:
    from sqlalchemy import text

    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return "ok"
    except Exception as exc:
        return f"error: {str(exc)[:80]}"


def health_response(checks: dict, critical: tuple = ("database",)) -> JSONResponse:
    healthy = all(checks.get(c) == "ok" for c in critical if c in checks)
    overall = "ok" if all(v == "ok" for v in checks.values()) else ("degraded" if healthy else "down")
    return JSONResponse(
        {"status": overall, "service": SERVICE_NAME, "checks": checks, "timestamp": datetime.now(timezone.utc).isoformat()},
        status_code=200 if healthy else 503,
    )


# --------------------------------------------------------------------------- events
def publish_event(routing_key: str, payload: dict, correlation_id: Optional[str] = None) -> None:
    """Publish a persistent JSON event to the topic exchange (publisher confirms on)."""
    import pika  # imported lazily: only services that publish need pika

    cid = correlation_id or correlation_id_var.get()
    params = pika.URLParameters(RABBITMQ_URL)
    params.socket_timeout = 5
    params.blocked_connection_timeout = 5
    params.connection_attempts = 1
    conn = pika.BlockingConnection(params)
    try:
        ch = conn.channel()
        ch.exchange_declare(exchange=EVENTS_EXCHANGE, exchange_type="topic", durable=True)
        ch.confirm_delivery()
        ch.basic_publish(
            exchange=EVENTS_EXCHANGE,
            routing_key=routing_key,
            body=json.dumps(payload, default=str).encode(),
            properties=pika.BasicProperties(
                content_type="application/json",
                delivery_mode=2,
                correlation_id=cid,
                message_id=str(payload.get("event_id", uuid.uuid4())),
                headers={"x-correlation-id": cid},
            ),
            mandatory=False,
        )
        log_event("event_published", routing_key=routing_key, event_id=payload.get("event_id"))
    finally:
        conn.close()


def utcnow() -> datetime:
    return datetime.now(timezone.utc)
