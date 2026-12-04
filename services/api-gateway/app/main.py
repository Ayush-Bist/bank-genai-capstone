"""api-gateway: single entry point. Routing, JWT validation (delegated to auth-service, cached),
per-client rate limiting, correlation IDs, aggregated health. Owns no data."""
import asyncio
import hashlib
import os
import re
import time
from collections import defaultdict, deque
from pathlib import Path

import httpx
from fastapi import Request
from fastapi.responses import FileResponse, JSONResponse, Response

from app.common import ApiError, correlation_id_var, create_app, error_body, log_event, utcnow

SERVICES = {
    "auth": os.getenv("AUTH_SERVICE_URL", "http://auth-service:8000"),
    "customer": os.getenv("CUSTOMER_SERVICE_URL", "http://customer-service:8000"),
    "account": os.getenv("ACCOUNT_SERVICE_URL", "http://account-service:8000"),
    "transaction": os.getenv("TRANSACTION_SERVICE_URL", "http://transaction-service:8000"),
    "notification": os.getenv("NOTIFICATION_SERVICE_URL", "http://notification-service:8000"),
    "document": os.getenv("DOCUMENT_SERVICE_URL", "http://document-service:8000"),
    "ai": os.getenv("AI_SERVICE_URL", "http://ai-assistant-service:8000"),
}
# Ordered routing table: first match wins.
ROUTES = [
    (re.compile(r"^/auth/(register|login)$"), "auth", False),
    (re.compile(r"^/auth(/.*)?$"), "auth", True),
    (re.compile(r"^/customers(/.*)?$"), "customer", True),
    (re.compile(r"^/accounts/[^/]+/statement$"), "transaction", True),
    (re.compile(r"^/accounts(/.*)?$"), "account", True),
    (re.compile(r"^/transactions(/.*)?$"), "transaction", True),
    (re.compile(r"^/notifications(/.*)?$"), "notification", True),
    (re.compile(r"^/documents(/.*)?$"), "document", True),
    (re.compile(r"^/ai(/.*)?$"), "ai", True),
]
RATE_LIMIT = int(os.getenv("GATEWAY_RATE_LIMIT_PER_MINUTE", "120"))
TOKEN_CACHE_SECONDS = int(os.getenv("TOKEN_CACHE_SECONDS", "30"))
DEFAULT_TIMEOUT = float(os.getenv("GATEWAY_TIMEOUT_SECONDS", "10"))
AI_TIMEOUT = float(os.getenv("GATEWAY_AI_TIMEOUT_SECONDS", "120"))
FORWARD_HEADERS = {"authorization", "content-type", "accept", "idempotency-key", "x-correlation-id"}
STATIC_DIR = Path(__file__).parent / "static"

app = create_app("api-gateway", "Single entry point for the AI-enabled bank platform")
client: httpx.AsyncClient | None = None
_token_cache: dict[str, tuple[float, dict]] = {}
_hits: dict[str, deque] = defaultdict(deque)


@app.on_event("startup")
async def startup():
    global client
    client = httpx.AsyncClient(timeout=httpx.Timeout(DEFAULT_TIMEOUT, connect=3.0))


@app.on_event("shutdown")
async def shutdown():
    if client:
        await client.aclose()


def _err(status: int, code: str, message: str, headers: dict | None = None) -> JSONResponse:
    return JSONResponse(error_body(status, code, message), status_code=status, headers=headers)


def _rate_limited(key: str) -> int:
    """Sliding 60s window. Returns seconds to wait, or 0 if allowed."""
    now = time.monotonic()
    q = _hits[key]
    while q and now - q[0] > 60:
        q.popleft()
    if len(q) >= RATE_LIMIT:
        return int(60 - (now - q[0])) + 1
    q.append(now)
    return 0


async def _validate(auth_header: str) -> dict:
    key = hashlib.sha256(auth_header.encode()).hexdigest()
    hit = _token_cache.get(key)
    if hit and hit[0] > time.monotonic():
        return hit[1]
    try:
        r = await client.get(f"{SERVICES['auth']}/auth/validate", timeout=5.0,
                             headers={"Authorization": auth_header, "X-Correlation-ID": correlation_id_var.get()})
    except httpx.HTTPError:
        raise ApiError(503, "AUTH_UNAVAILABLE", "Authentication service unavailable")
    if r.status_code >= 500:
        raise ApiError(503, "AUTH_UNAVAILABLE", "Authentication service error")
    if r.status_code != 200:
        body = r.json().get("error", {}) if r.headers.get("content-type", "").startswith("application/json") else {}
        raise ApiError(401, body.get("code", "UNAUTHORIZED"), body.get("message", "Invalid or expired token"))
    claims = r.json()
    if len(_token_cache) > 5000:
        _token_cache.clear()
    _token_cache[key] = (time.monotonic() + TOKEN_CACHE_SECONDS, claims)
    return claims


@app.get("/health")
async def health():
    async def check(name, url):
        try:
            r = await client.get(f"{url}/health", timeout=3.0)
            body = r.json()
            return name, {"status": body.get("status", "unknown"), "http": r.status_code, "checks": body.get("checks")}
        except Exception as exc:
            return name, {"status": "down", "error": type(exc).__name__}

    results = dict(await asyncio.gather(*(check(n, u) for n, u in SERVICES.items())))
    overall = "ok" if all(v["status"] == "ok" for v in results.values()) else "degraded"
    return {"status": overall, "service": "api-gateway", "timestamp": utcnow().isoformat(), "services": results}


@app.get("/health/live")
async def live():
    return {"status": "ok", "service": "api-gateway"}


@app.get("/", include_in_schema=False)
async def ui():
    return FileResponse(STATIC_DIR / "index.html")


@app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
async def proxy(path: str, request: Request):
    full_path = "/" + path
    if full_path.startswith("/internal") or "/internal/" in full_path:
        return _err(404, "NOT_FOUND", "Route not found")
    match = next(((svc, auth) for rx, svc, auth in ROUTES if rx.match(full_path)), None)
    if not match:
        return _err(404, "NOT_FOUND", f"No route for {full_path}")
    service, needs_auth = match

    client_key = request.client.host if request.client else "unknown"
    if needs_auth:
        auth_header = request.headers.get("authorization", "")
        if not auth_header.lower().startswith("bearer "):
            return _err(401, "UNAUTHORIZED", "Missing bearer token", {"WWW-Authenticate": "Bearer"})
        try:
            claims = await _validate(auth_header)
        except ApiError as exc:
            return _err(exc.status, exc.code, exc.message)
        client_key = f"user:{claims['user_id']}"

    wait = _rate_limited(client_key)
    if wait:
        log_event("gateway_rate_limited", client=client_key, path=full_path)
        return _err(429, "RATE_LIMITED", f"Too many requests. Limit is {RATE_LIMIT}/minute.", {"Retry-After": str(wait)})

    headers = {k: v for k, v in request.headers.items() if k.lower() in FORWARD_HEADERS}
    headers["X-Correlation-ID"] = correlation_id_var.get()
    headers["X-Forwarded-For"] = request.client.host if request.client else ""
    timeout = AI_TIMEOUT if service == "ai" else DEFAULT_TIMEOUT
    url = f"{SERVICES[service]}{full_path}"
    try:
        upstream = await client.request(request.method, url, params=request.query_params, headers=headers,
                                        content=await request.body(), timeout=httpx.Timeout(timeout, connect=3.0))
    except httpx.TimeoutException:
        log_event("gateway_upstream_timeout", service=service, path=full_path)
        return _err(504, "UPSTREAM_TIMEOUT", f"{service}-service did not respond within {timeout:.0f}s")
    except httpx.HTTPError:
        log_event("gateway_upstream_unavailable", service=service, path=full_path)
        return _err(503, "SERVICE_UNAVAILABLE", f"{service}-service is unavailable")

    passthrough = {k: v for k, v in upstream.headers.items()
                   if k.lower() in {"content-type", "content-disposition", "retry-after", "idempotent-replay"}}
    return Response(content=upstream.content, status_code=upstream.status_code, headers=passthrough)
