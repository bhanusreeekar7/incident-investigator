import json
import os
import time
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import jwt
from fastapi import FastAPI, Header, HTTPException, Request, Response
from pydantic import BaseModel

from app.db import DB_PATH, LOG_PATH, get_conn

JWT_SECRET = "dev-signing-secret-do-not-use-in-prod"
ALLOWED_ORIGINS = ["http://localhost:3000", "https://dashboard.acme.io"]

app = FastAPI(title="Acme Billing API")

# Simple in-memory state used by cache and rate-limit endpoints
PLAN_CACHE: dict[int, str] = {}
RATE_LIMIT_BUCKETS: dict[str, list[float]] = {}
_LOG_COUNTER = 0


def reset_runtime_state() -> None:
    global _LOG_COUNTER
    PLAN_CACHE.clear()
    RATE_LIMIT_BUCKETS.clear()
    _LOG_COUNTER = 0
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    LOG_PATH.write_text("", encoding="utf-8")


def write_log(
    level: str,
    endpoint: str,
    status: int,
    msg: str,
    user_id: Optional[int] = None,
    details: Optional[dict[str, Any]] = None,
    log_path: Path = LOG_PATH,
) -> str:
    global _LOG_COUNTER
    _LOG_COUNTER += 1
    log_id = f"log_{_LOG_COUNTER:04d}"
    entry = {
        "id": log_id,
        "ts": datetime.now(timezone.utc).isoformat(),
        "level": level,
        "endpoint": endpoint,
        "user_id": user_id,
        "status": status,
        "msg": msg,
        "details": details or {},
    }
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")
    return log_id


def active_bug() -> str:
    return os.getenv("BUG_ID", "").strip()


def make_token(user_id: int, expired: bool = False) -> str:
    now = datetime.now(timezone.utc)
    exp = now - timedelta(hours=2) if expired else now + timedelta(hours=1)
    return jwt.encode({"sub": str(user_id), "exp": exp}, JWT_SECRET, algorithm="HS256")


def decode_auth(authorization: Optional[str], endpoint: str) -> int:
    if not authorization:
        write_log("WARN", endpoint, 401, "missing_authorization_header")
        raise HTTPException(status_code=401, detail="Missing Authorization header")

    if not authorization.startswith("Bearer "):
        write_log(
            "WARN",
            endpoint,
            401,
            "auth_header_invalid",
            details={"header_prefix": authorization[:12]},
        )
        raise HTTPException(status_code=401, detail="Authorization header must use Bearer scheme")

    token = authorization.split(" ", 1)[1].strip()
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=["HS256"])
        return int(payload["sub"])
    except jwt.ExpiredSignatureError:
        unverified = jwt.decode(token, options={"verify_signature": False})
        write_log(
            "WARN",
            endpoint,
            401,
            "jwt_expired",
            user_id=int(unverified.get("sub", 0)) or None,
            details={"exp": unverified.get("exp")},
        )
        raise HTTPException(status_code=401, detail="Token has expired")
    except jwt.InvalidTokenError as exc:
        write_log("WARN", endpoint, 401, "jwt_invalid", details={"error": str(exc)})
        raise HTTPException(status_code=401, detail="Invalid token")


def check_cors(origin: Optional[str], endpoint: str, user_id: Optional[int] = None) -> None:
    if origin and origin not in ALLOWED_ORIGINS:
        write_log(
            "ERROR",
            endpoint,
            403,
            "cors_origin_blocked",
            user_id=user_id,
            details={"origin": origin, "allowed_origins": ALLOWED_ORIGINS},
        )
        raise HTTPException(status_code=403, detail="Origin not allowed by CORS policy")


@app.get("/account/plan")
def get_account_plan(
    authorization: Optional[str] = Header(default=None),
    origin: Optional[str] = Header(default=None),
):
    endpoint = "GET /account/plan"
    user_id = decode_auth(authorization, endpoint)
    check_cors(origin, endpoint, user_id=user_id)

    # Bug: stale_cache returns cached plan without checking whether DB was updated
    if active_bug() == "stale_cache" and user_id in PLAN_CACHE:
        cached = PLAN_CACHE[user_id]
        write_log(
            "INFO",
            endpoint,
            200,
            "served_plan_from_cache",
            user_id=user_id,
            details={"cached_plan": cached, "cache_hit": True},
        )
        return {"user_id": user_id, "plan": cached, "source": "cache"}

    conn = get_conn(DB_PATH)
    sub = conn.execute(
        "SELECT plan, status, expires_at FROM subscriptions WHERE user_id = ?",
        (user_id,),
    ).fetchone()
    conn.close()

    if not sub:
        write_log(
            "WARN",
            endpoint,
            200,
            "subscription_row_missing",
            user_id=user_id,
            details={"fallback_plan": "free"},
        )
        return {"user_id": user_id, "plan": "free", "status": "none"}

    expires_at = datetime.fromisoformat(sub["expires_at"])

    # Bug: timezone_expiry compares UTC timestamp against local IST (+5:30) wall clock
    if active_bug() == "timezone_expiry":
        fake_local_now = datetime.now(timezone.utc) + timedelta(hours=5, minutes=30)
        if expires_at.replace(tzinfo=None) < fake_local_now.replace(tzinfo=None):
            write_log(
                "WARN",
                endpoint,
                200,
                "subscription_marked_expired",
                user_id=user_id,
                details={
                    "expires_at_utc": sub["expires_at"],
                    "compared_against_naive": fake_local_now.replace(tzinfo=None).isoformat(),
                },
            )
            return {"user_id": user_id, "plan": "free", "status": "expired"}

    PLAN_CACHE[user_id] = sub["plan"]
    write_log("INFO", endpoint, 200, "plan_loaded", user_id=user_id, details={"plan": sub["plan"]})
    return {"user_id": user_id, "plan": sub["plan"], "status": sub["status"]}


@app.get("/admin/audit")
def get_admin_audit(authorization: Optional[str] = Header(default=None)):
    endpoint = "GET /admin/audit"
    user_id = decode_auth(authorization, endpoint)

    conn = get_conn(DB_PATH)
    user = conn.execute("SELECT email, role FROM users WHERE id = ?", (user_id,)).fetchone()
    conn.close()

    if not user or user["role"] != "admin":
        role = user["role"] if user else "unknown"
        write_log(
            "WARN",
            endpoint,
            403,
            "rbac_permission_denied",
            user_id=user_id,
            details={"actual_role": role, "required_role": "admin"},
        )
        raise HTTPException(status_code=403, detail="Admin role required")

    write_log("INFO", endpoint, 200, "audit_accessed", user_id=user_id)
    return {"status": "ok", "entries": 42}


@app.get("/orders")
def list_orders(
    authorization: Optional[str] = Header(default=None),
    origin: Optional[str] = Header(default=None),
    x_api_key: Optional[str] = Header(default=None),
):
    endpoint = "GET /orders"
    user_id = decode_auth(authorization, endpoint)
    check_cors(origin, endpoint, user_id=user_id)

    # Bug: rate_limit_429 triggers after 5 requests in 10s
    if active_bug() == "rate_limit_429":
        key = x_api_key or f"user-{user_id}"
        now = time.time()
        window = [t for t in RATE_LIMIT_BUCKETS.get(key, []) if now - t < 10.0]
        window.append(now)
        RATE_LIMIT_BUCKETS[key] = window
        if len(window) > 5:
            write_log(
                "WARN",
                endpoint,
                429,
                "rate_limit_exceeded",
                user_id=user_id,
                details={"requests_in_window": len(window), "limit": 5, "retry_after_sec": 60},
            )
            return Response(
                content=json.dumps({"detail": "Rate limit exceeded"}),
                status_code=429,
                headers={"Retry-After": "60"},
                media_type="application/json",
            )

    conn = get_conn(DB_PATH)
    rows = conn.execute(
        "SELECT id, amount_cents, status, created_at FROM orders WHERE user_id = ? LIMIT 20",
        (user_id,),
    ).fetchall()
    conn.close()
    write_log("INFO", endpoint, 200, "orders_listed", user_id=user_id, details={"count": len(rows)})
    return {"orders": [dict(r) for r in rows]}


@app.get("/orders/search")
def search_orders(q: str = "", authorization: Optional[str] = Header(default=None)):
    endpoint = "GET /orders/search"
    user_id = decode_auth(authorization, endpoint)
    conn = get_conn(DB_PATH)
    t0 = time.perf_counter()

    if active_bug() == "slow_sql":
        # Deliberately unindexed correlated subquery with leading wildcard LIKE and full sort
        sql = """
            SELECT o.id, o.amount_cents, o.notes
            FROM orders o
            WHERE o.notes LIKE ?
              AND (SELECT COUNT(*) FROM orders o2 WHERE o2.notes LIKE '%' || substr(o.notes, 1, 14) || '%') > 0
            ORDER BY o.id DESC
        """
        rows = conn.execute(sql, (f"%{q}%",)).fetchall()
        elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
        conn.close()
        if elapsed_ms > 100:
            write_log(
                "ERROR",
                endpoint,
                504,
                "slow_sql_query_timeout",
                user_id=user_id,
                details={
                    "elapsed_ms": elapsed_ms,
                    "threshold_ms": 100,
                    "query_pattern": "unindexed LIKE '%...%' + correlated subquery + ORDER BY",
                },
            )
            raise HTTPException(status_code=504, detail="Order search timed out")
        return {"orders": [dict(r) for r in rows[:20]]}

    rows = conn.execute(
        "SELECT id, amount_cents, notes FROM orders WHERE user_id = ? LIMIT 20",
        (user_id,),
    ).fetchall()
    conn.close()
    return {"orders": [dict(r) for r in rows]}


class DeductBody(BaseModel):
    amount: int


@app.post("/credits/deduct")
def deduct_credits(body: DeductBody, authorization: Optional[str] = Header(default=None)):
    endpoint = "POST /credits/deduct"
    user_id = decode_auth(authorization, endpoint)

    conn = get_conn(DB_PATH)
    row = conn.execute("SELECT credits FROM users WHERE id = ?", (user_id,)).fetchone()
    current = row["credits"]

    if current < body.amount:
        conn.close()
        raise HTTPException(status_code=400, detail="Insufficient credits")

    # Bug: balance_race_condition does a non-atomic read -> delay -> write
    if active_bug() == "balance_race_condition":
        time.sleep(0.08)

    new_balance = current - body.amount
    conn.execute("UPDATE users SET credits = ? WHERE id = ?", (new_balance, user_id))
    conn.commit()
    conn.close()

    write_log(
        "INFO",
        endpoint,
        200,
        "credits_deducted",
        user_id=user_id,
        details={"read_balance": current, "deducted": body.amount, "written_balance": new_balance},
    )
    return {"user_id": user_id, "remaining_credits": new_balance}


class WebhookPayload(BaseModel):
    event_id: str
    user_id: int
    amount_cents: int
    plan: str = "pro"


@app.post("/webhooks/payment")
def payment_webhook(
    payload: WebhookPayload,
    x_webhook_secret: Optional[str] = Header(default=None),
):
    endpoint = "POST /webhooks/payment"
    # Bug: bad_env_var reads WEBHOOK_SECRET without stripping trailing whitespace/newline
    expected_secret = os.getenv("WEBHOOK_SECRET", "whsec_live_98765")
    if x_webhook_secret != expected_secret:
        write_log(
            "ERROR",
            endpoint,
            401,
            "webhook_signature_mismatch",
            user_id=payload.user_id,
            details={
                "received_len": len(x_webhook_secret or ""),
                "expected_env_len": len(expected_secret),
                "env_var": "WEBHOOK_SECRET",
            },
        )
        raise HTTPException(status_code=401, detail="Invalid webhook secret")

    conn = get_conn(DB_PATH)
    if active_bug() != "duplicate_webhook":
        existing = conn.execute(
            "SELECT id FROM invoices WHERE event_id = ?", (payload.event_id,)
        ).fetchone()
        if existing:
            conn.close()
            return {"status": "duplicate_ignored"}

    now_iso = datetime.now(timezone.utc).isoformat()
    conn.execute(
        "INSERT INTO invoices (user_id, event_id, amount_cents, created_at) VALUES (?, ?, ?, ?)",
        (payload.user_id, payload.event_id, payload.amount_cents, now_iso),
    )

    # Bug: missing_subscription_row records the invoice but skips inserting/updating subscriptions
    if active_bug() != "missing_subscription_row":
        expires = (datetime.now(timezone.utc) + timedelta(days=30)).isoformat()
        conn.execute(
            "INSERT INTO subscriptions (user_id, plan, status, expires_at) VALUES (?, ?, 'active', ?)",
            (payload.user_id, payload.plan, expires),
        )
        conn.execute("UPDATE users SET plan = ? WHERE id = ?", (payload.plan, payload.user_id))

    conn.commit()
    conn.close()

    write_log(
        "INFO",
        endpoint,
        200,
        "webhook_processed",
        user_id=payload.user_id,
        details={"event_id": payload.event_id, "amount_cents": payload.amount_cents},
    )
    return {"status": "processed"}


@app.get("/profile/export")
def export_profile(authorization: Optional[str] = Header(default=None)):
    endpoint = "GET /profile/export"
    user_id = decode_auth(authorization, endpoint)

    conn = get_conn(DB_PATH)
    user = conn.execute(
        "SELECT id, email, billing_email, plan FROM users WHERE id = ?",
        (user_id,),
    ).fetchone()
    conn.close()

    try:
        # Bug: api_500_none_crash calls .lower() on nullable billing_email
        normalized_billing = user["billing_email"].lower()
        return {"email": user["email"], "billing_email": normalized_billing, "plan": user["plan"]}
    except Exception as exc:
        write_log(
            "ERROR",
            endpoint,
            500,
            "unhandled_exception",
            user_id=user_id,
            details={"error": repr(exc), "trace": traceback.format_exc().splitlines()[-3:]},
        )
        raise HTTPException(status_code=500, detail="Internal server error")


@app.post("/checkout")
def checkout(request: Request):
    # Bug: insufficient_evidence returns 500 without logging details or persisting anything
    if active_bug() == "insufficient_evidence":
        write_log("INFO", "POST /checkout", 500, "request_failed_no_debug_context")
        raise HTTPException(status_code=500, detail="Checkout failed")
    return {"status": "ok"}
