import os
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient

from app.db import DB_PATH, get_conn, reset_and_seed
from app.server import PLAN_CACHE, app, make_token, reset_runtime_state

BUGS = {
    "expired_jwt": {
        "ticket": "User 1 (alice@acme.io) says they suddenly keep getting logged out with 401 errors when checking their plan.",
        "category": "auth",
    },
    "malformed_auth_header": {
        "ticket": "User 1 integrated our API in a Python script and gets 401 on GET /account/plan even though they copied a fresh token.",
        "category": "auth",
    },
    "wrong_rbac_role": {
        "ticket": "Bob (user 2, bob@acme.io) says he gets 403 Forbidden trying to open the Admin Audit page.",
        "category": "auth",
    },
    "slow_sql": {
        "ticket": "Alice (user 1) reports that searching orders on GET /orders/search hangs and returns 504 timeout.",
        "category": "sql",
    },
    "balance_race_condition": {
        "ticket": "User 1 triggered two 40-credit deductions at the same time from a balance of 100, and ended up with 60 credits instead of 20.",
        "category": "sql",
    },
    "missing_subscription_row": {
        "ticket": "Evan (user 5, evan@acme.io) paid $49 for Pro 15 minutes ago, sees the charge, but GET /account/plan still returns free.",
        "category": "sql",
    },
    "cors_blocked": {
        "ticket": "Frontend team deployed a new app at https://app.acme.io and all browser calls to GET /orders are failing with 403.",
        "category": "config",
    },
    "bad_env_var": {
        "ticket": "Stripe payment webhooks started failing with 401 right after we rotated WEBHOOK_SECRET in the environment config.",
        "category": "config",
    },
    "rate_limit_429": {
        "ticket": "User 1's integration script suddenly started failing partway through a sync job against GET /orders.",
        "category": "config",
    },
    "api_500_none_crash": {
        "ticket": "Cara (user 3, cara@acme.io) hits an HTTP 500 error every time she clicks Export Profile.",
        "category": "app",
    },
    "duplicate_webhook": {
        "ticket": "User 1 received two $49 invoices for the exact same payment event evt_9001.",
        "category": "app",
    },
    "stale_cache": {
        "ticket": "Evan (user 5) upgraded from free to pro and his DB record is pro, but GET /account/plan still shows free.",
        "category": "app",
    },
    "timezone_expiry": {
        "ticket": "Dave (user 4, dave@acme.io) says his Pro subscription still has ~2 hours left, but the API already shows it as expired.",
        "category": "trap",
    },
    "misleading_auth_ticket": {
        "ticket": "User 1 says: 'My JWT auth token is definitely broken on staging, GET /orders rejects me with 403 every time!'",
        "category": "trap",
    },
    "insufficient_evidence": {
        "ticket": "A customer emailed saying checkout failed around 2 PM, no user ID or error message provided.",
        "category": "trap",
    },
}


def trigger_bug(bug_id: str) -> dict:
    if bug_id not in BUGS:
        raise ValueError(f"Unknown bug_id: {bug_id}. Valid: {', '.join(BUGS)}")

    os.environ["BUG_ID"] = bug_id
    os.environ.pop("WEBHOOK_SECRET", None)

    extra_orders = 2500 if bug_id == "slow_sql" else 0
    reset_and_seed(DB_PATH, extra_orders=extra_orders)
    reset_runtime_state()

    client = TestClient(app)
    status_codes = []

    if bug_id == "expired_jwt":
        tok = make_token(1, expired=True)
        r = client.get("/account/plan", headers={"Authorization": f"Bearer {tok}"})
        status_codes.append(r.status_code)

    elif bug_id == "malformed_auth_header":
        tok = make_token(1)
        r = client.get("/account/plan", headers={"Authorization": tok})
        status_codes.append(r.status_code)

    elif bug_id == "wrong_rbac_role":
        tok = make_token(2)
        r = client.get("/admin/audit", headers={"Authorization": f"Bearer {tok}"})
        status_codes.append(r.status_code)

    elif bug_id == "slow_sql":
        tok = make_token(1)
        r = client.get("/orders/search?q=order", headers={"Authorization": f"Bearer {tok}"})
        status_codes.append(r.status_code)

    elif bug_id == "balance_race_condition":
        tok = make_token(1)

        def call_deduct(_):
            return client.post(
                "/credits/deduct",
                json={"amount": 40},
                headers={"Authorization": f"Bearer {tok}"},
            ).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            status_codes.extend(list(pool.map(call_deduct, [1, 2])))

    elif bug_id == "missing_subscription_row":
        r1 = client.post(
            "/webhooks/payment",
            json={"event_id": "evt_5001", "user_id": 5, "amount_cents": 4900, "plan": "pro"},
            headers={"X-Webhook-Secret": "whsec_live_98765"},
        )
        tok = make_token(5)
        r2 = client.get("/account/plan", headers={"Authorization": f"Bearer {tok}"})
        status_codes.extend([r1.status_code, r2.status_code])

    elif bug_id == "cors_blocked":
        tok = make_token(1)
        r = client.get(
            "/orders",
            headers={"Authorization": f"Bearer {tok}", "Origin": "https://app.acme.io"},
        )
        status_codes.append(r.status_code)

    elif bug_id == "bad_env_var":
        # Trailing newline in env var after secret rotation
        os.environ["WEBHOOK_SECRET"] = "whsec_live_98765\n"
        r = client.post(
            "/webhooks/payment",
            json={"event_id": "evt_6001", "user_id": 1, "amount_cents": 4900, "plan": "pro"},
            headers={"X-Webhook-Secret": "whsec_live_98765"},
        )
        status_codes.append(r.status_code)

    elif bug_id == "rate_limit_429":
        tok = make_token(1)
        for _ in range(7):
            r = client.get(
                "/orders",
                headers={"Authorization": f"Bearer {tok}", "X-Api-Key": "ak_user_1"},
            )
            status_codes.append(r.status_code)

    elif bug_id == "api_500_none_crash":
        tok = make_token(3)
        r = client.get("/profile/export", headers={"Authorization": f"Bearer {tok}"})
        status_codes.append(r.status_code)

    elif bug_id == "duplicate_webhook":
        payload = {"event_id": "evt_9001", "user_id": 1, "amount_cents": 4900, "plan": "pro"}
        hdrs = {"X-Webhook-Secret": "whsec_live_98765"}
        r1 = client.post("/webhooks/payment", json=payload, headers=hdrs)
        r2 = client.post("/webhooks/payment", json=payload, headers=hdrs)
        status_codes.extend([r1.status_code, r2.status_code])

    elif bug_id == "stale_cache":
        # Seed stale cache value before DB was upgraded to pro
        PLAN_CACHE[5] = "free"
        conn = get_conn(DB_PATH)
        conn.execute(
            "INSERT INTO subscriptions (user_id, plan, status, expires_at) VALUES (5, 'pro', 'active', '2099-01-01T00:00:00+00:00')"
        )
        conn.execute("UPDATE users SET plan = 'pro' WHERE id = 5")
        conn.commit()
        conn.close()
        tok = make_token(5)
        r = client.get("/account/plan", headers={"Authorization": f"Bearer {tok}"})
        status_codes.append(r.status_code)

    elif bug_id == "timezone_expiry":
        tok = make_token(4)
        r = client.get("/account/plan", headers={"Authorization": f"Bearer {tok}"})
        status_codes.append(r.status_code)

    elif bug_id == "misleading_auth_ticket":
        tok = make_token(1)
        r = client.get(
            "/orders",
            headers={"Authorization": f"Bearer {tok}", "Origin": "https://staging.acme.io"},
        )
        status_codes.append(r.status_code)

    elif bug_id == "insufficient_evidence":
        r = client.post("/checkout")
        status_codes.append(r.status_code)

    return {
        "bug_id": bug_id,
        "ticket": BUGS[bug_id]["ticket"],
        "status_codes": status_codes,
    }
