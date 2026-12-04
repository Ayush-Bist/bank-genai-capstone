"""Tiny HTTP client for the gateway, shared by the smoke test, upload, guardrail and experiment scripts."""
import os
import time
import uuid

import requests

GATEWAY = os.getenv("GATEWAY_URL", "http://localhost:8080").rstrip("/")
ADMIN_EMAIL = os.getenv("ADMIN_EMAIL", "admin@aurorabank.local")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")


class Api:
    def __init__(self, token: str | None = None, base: str = GATEWAY):
        self.base = base
        self.token = token
        self.last_correlation_id = None

    def request(self, method: str, path: str, expected=None, retries_on_429: int = 3, **kw):
        headers = kw.pop("headers", {})
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        headers.setdefault("X-Correlation-ID", f"script-{uuid.uuid4().hex[:12]}")
        for attempt in range(retries_on_429 + 1):
            r = requests.request(method, f"{self.base}{path}", headers=headers, timeout=180, **kw)
            if r.status_code == 429 and attempt < retries_on_429 and expected != 429:
                wait = int(r.headers.get("Retry-After", "10"))
                print(f"   (rate limited, waiting {wait}s)")
                time.sleep(wait)
                continue
            break
        self.last_correlation_id = r.headers.get("x-correlation-id")
        if expected is not None:
            allowed = expected if isinstance(expected, (list, tuple, set)) else [expected]
            if r.status_code not in allowed:
                raise AssertionError(f"{method} {path} -> {r.status_code} (expected {expected}): {r.text[:400]}")
        return r

    def get(self, path, **kw):
        return self.request("GET", path, **kw)

    def post(self, path, **kw):
        return self.request("POST", path, **kw)

    def delete(self, path, **kw):
        return self.request("DELETE", path, **kw)


def login(email: str, password: str) -> Api:
    r = Api().post("/auth/login", json={"email": email, "password": password}, expected=200)
    return Api(r.json()["access_token"])


def admin() -> Api:
    if not ADMIN_PASSWORD:
        raise SystemExit("ADMIN_PASSWORD is empty - set it in .env")
    return login(ADMIN_EMAIL, ADMIN_PASSWORD)


def register_customer(name: str, suffix: str | None = None) -> tuple[Api, dict]:
    """Register + login + create profile. Returns (api, info)."""
    suffix = suffix or uuid.uuid4().hex[:6]
    email = f"{name.lower()}.{suffix}@example.com"
    password = "Passw0rd!" + suffix
    Api().post("/auth/register", json={"email": email, "password": password, "full_name": f"{name} Demo"}, expected=201)
    api = login(email, password)
    profile = api.post("/customers", json={"full_name": f"{name} Demo", "phone": "+91 90000 00000",
                                           "id_document_type": "PAN", "id_document_number": "ABCDE1234F"},
                       expected=201).json()
    return api, {"email": email, "password": password, "profile": profile}
