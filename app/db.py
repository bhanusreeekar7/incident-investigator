import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
DB_PATH = DATA_DIR / "app.db"
LOG_PATH = DATA_DIR / "app.log"


def get_conn(db_path: Path = DB_PATH) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def reset_and_seed(db_path: Path = DB_PATH, extra_orders: int = 0) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()

    conn = get_conn(db_path)
    cur = conn.cursor()

    cur.executescript(
        """
        CREATE TABLE users (
            id INTEGER PRIMARY KEY,
            email TEXT NOT NULL UNIQUE,
            role TEXT NOT NULL,
            billing_email TEXT,
            credits INTEGER NOT NULL DEFAULT 100,
            plan TEXT NOT NULL DEFAULT 'free'
        );

        CREATE TABLE subscriptions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            plan TEXT NOT NULL,
            status TEXT NOT NULL,
            expires_at TEXT NOT NULL
        );

        CREATE TABLE orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            amount_cents INTEGER NOT NULL,
            status TEXT NOT NULL,
            created_at TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT ''
        );

        CREATE TABLE invoices (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            event_id TEXT NOT NULL,
            amount_cents INTEGER NOT NULL,
            created_at TEXT NOT NULL
        );
        """
    )

    now_utc = datetime.now(timezone.utc)
    future_30d = (now_utc + timedelta(days=30)).isoformat()
    # 2 hours in the future in UTC (used by timezone_expiry bug where local offset is +5:30)
    future_2h = (now_utc + timedelta(hours=2)).isoformat()

    users = [
        (1, "alice@acme.io", "admin", "billing-alice@acme.io", 100, "pro"),
        (2, "bob@acme.io", "viewer", "billing-bob@acme.io", 100, "pro"),
        (3, "cara@acme.io", "member", None, 50, "free"),
        (4, "dave@acme.io", "member", "dave@acme.io", 100, "pro"),
        (5, "evan@acme.io", "member", "evan@acme.io", 100, "free"),
    ]
    cur.executemany(
        "INSERT INTO users (id, email, role, billing_email, credits, plan) VALUES (?, ?, ?, ?, ?, ?)",
        users,
    )

    subs = [
        (1, "pro", "active", future_30d),
        (2, "pro", "active", future_30d),
        (4, "pro", "active", future_2h),
    ]
    cur.executemany(
        "INSERT INTO subscriptions (user_id, plan, status, expires_at) VALUES (?, ?, ?, ?)",
        subs,
    )

    base_orders = [
        (1, 4900, "paid", (now_utc - timedelta(days=2)).isoformat(), "pro monthly upgrade"),
        (2, 4900, "paid", (now_utc - timedelta(days=1)).isoformat(), "pro monthly renewal"),
        (5, 4900, "paid", (now_utc - timedelta(minutes=15)).isoformat(), "pro upgrade checkout"),
    ]
    cur.executemany(
        "INSERT INTO orders (user_id, amount_cents, status, created_at, notes) VALUES (?, ?, ?, ?, ?)",
        base_orders,
    )

    if extra_orders > 0:
        bulk = [
            (1, 1000 + (i % 500), "paid", now_utc.isoformat(), f"order batch item {i} priority_tag_{i % 17}")
            for i in range(extra_orders)
        ]
        cur.executemany(
            "INSERT INTO orders (user_id, amount_cents, status, created_at, notes) VALUES (?, ?, ?, ?, ?)",
            bulk,
        )

    conn.commit()
    conn.close()
