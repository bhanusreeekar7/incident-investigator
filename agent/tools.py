import json
import re
import sqlite3
from pathlib import Path
from typing import Any

from app.db import DB_PATH, LOG_PATH, ROOT_DIR

APP_DIR = ROOT_DIR / "app"
DOCS_DIR = ROOT_DIR / "docs"

FORBIDDEN_SQL = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|REPLACE|ATTACH|DETACH|VACUUM|REINDEX)\b",
    re.IGNORECASE,
)


def read_logs(keyword: str = "", limit: int = 30, log_path: Path = LOG_PATH) -> dict[str, Any]:
    if not log_path.exists():
        return {"entries": [], "note": "Log file does not exist yet."}

    limit = max(1, min(int(limit), 100))
    needle = keyword.lower().strip()
    matches = []

    for line in log_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        if needle and needle not in line.lower():
            continue
        try:
            matches.append(json.loads(line))
        except json.JSONDecodeError:
            matches.append({"raw": line})

    return {"count": len(matches), "entries": matches[-limit:]}


def query_db(sql: str, db_path: Path = DB_PATH) -> dict[str, Any]:
    cleaned = sql.strip().rstrip(";")
    if not cleaned:
        return {"error": "Empty SQL query."}

    if ";" in cleaned:
        return {"error": "Multiple SQL statements are not allowed."}

    upper = cleaned.upper()
    if not (upper.startswith("SELECT") or upper.startswith("PRAGMA TABLE_INFO") or upper.startswith("EXPLAIN")):
        return {"error": "Only read-only SELECT, EXPLAIN, or PRAGMA table_info queries are allowed."}

    if FORBIDDEN_SQL.search(cleaned):
        return {"error": "Write or schema-modifying SQL keywords are blocked."}

    if not db_path.exists():
        return {"error": "Database file does not exist yet."}

    uri = f"file:{db_path.resolve().as_posix()}?mode=ro"
    try:
        conn = sqlite3.connect(uri, uri=True)
        conn.row_factory = sqlite3.Row
        rows = conn.execute(cleaned).fetchmany(30)
        conn.close()
        return {"row_count": len(rows), "rows": [dict(r) for r in rows]}
    except sqlite3.Error as exc:
        return {"error": f"SQLite error: {exc}"}


def search_code(query: str, code_dir: Path = APP_DIR) -> dict[str, Any]:
    needle = query.lower().strip()
    if not needle:
        return {"error": "Provide a non-empty search term."}

    hits = []
    for path in sorted(code_dir.glob("*.py")):
        lines = path.read_text(encoding="utf-8").splitlines()
        for idx, line in enumerate(lines, start=1):
            if needle in line.lower():
                start = max(1, idx - 2)
                end = min(len(lines), idx + 2)
                snippet = "\n".join(f"{n}: {lines[n - 1]}" for n in range(start, end + 1))
                hits.append({"file": f"app/{path.name}", "line": idx, "snippet": snippet})
                if len(hits) >= 12:
                    return {"hits": hits, "truncated": True}

    return {"hits": hits, "truncated": False}


def search_docs(query: str, docs_dir: Path = DOCS_DIR) -> dict[str, Any]:
    needle = query.lower().strip()
    hits = []
    if not docs_dir.exists():
        return {"hits": []}

    for path in sorted(docs_dir.rglob("*.md")):
        text = path.read_text(encoding="utf-8")
        lines = text.splitlines()
        rel = path.relative_to(ROOT_DIR).as_posix()
        if not needle:
            hits.append({"file": rel, "snippet": text[:800]})
            continue
        for idx, line in enumerate(lines, start=1):
            if needle in line.lower():
                start = max(1, idx - 2)
                end = min(len(lines), idx + 3)
                snippet = "\n".join(lines[start - 1 : end])
                hits.append({"file": rel, "line": idx, "snippet": snippet})
                if len(hits) >= 10:
                    return {"hits": hits, "truncated": True}

    return {"hits": hits, "truncated": False}


def verify_evidence(
    evidence: list[dict[str, Any]],
    log_path: Path = LOG_PATH,
    root_dir: Path = ROOT_DIR,
) -> dict[str, Any]:
    known_log_ids = set()
    if log_path.exists():
        for line in log_path.read_text(encoding="utf-8").splitlines():
            try:
                known_log_ids.add(json.loads(line).get("id"))
            except json.JSONDecodeError:
                pass

    checked = []
    issues = []

    for item in evidence or []:
        source = str(item.get("source", "")).lower()
        ref = str(item.get("ref", "")).strip()
        ok = True
        note = "ok"

        if source == "log":
            if ref not in known_log_ids:
                ok = False
                note = f"Log id '{ref}' not found in data/app.log"
        elif source == "code":
            file_part = ref.split(":")[0].strip()
            if not file_part or not (root_dir / file_part).exists():
                ok = False
                note = f"Code file '{file_part}' not found"
        elif source == "doc":
            file_part = ref.split(":")[0].strip()
            if not file_part or not (root_dir / file_part).exists():
                ok = False
                note = f"Doc file '{file_part}' not found"
        elif source == "db":
            if not ref:
                ok = False
                note = "Missing DB table/query reference"

        checked.append({"source": source, "ref": ref, "valid": ok, "note": note})
        if not ok:
            issues.append(note)

    return {"all_valid": len(issues) == 0 and len(checked) > 0, "checked": checked, "issues": issues}


TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "read_logs",
            "description": "Search structured JSON application logs in data/app.log. Leave keyword empty to inspect recent logs.",
            "parameters": {
                "type": "object",
                "properties": {
                    "keyword": {"type": "string", "description": "Optional substring filter (endpoint, user id, status, message)."},
                    "limit": {"type": "integer", "description": "Max log lines to return (default 30)."},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "query_db",
            "description": "Run a read-only SQLite query (SELECT, PRAGMA table_info, or EXPLAIN). Tables: users, subscriptions, orders, invoices.",
            "parameters": {
                "type": "object",
                "properties": {
                    "sql": {"type": "string", "description": "Read-only SQL query to run."},
                },
                "required": ["sql"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_code",
            "description": "Search the application source code in app/*.py for a keyword, endpoint, or variable name.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Text to search for in app/*.py."},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_docs",
            "description": "Search product documentation and saved KB articles in docs/.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Keyword to search in docs/. Empty string lists doc previews."},
                },
            },
        },
    },
]


def run_tool(name: str, args: dict[str, Any]) -> dict[str, Any]:
    if name == "read_logs":
        return read_logs(keyword=args.get("keyword", ""), limit=args.get("limit", 30))
    if name == "query_db":
        return query_db(sql=args.get("sql", ""))
    if name == "search_code":
        return search_code(query=args.get("query", ""))
    if name == "search_docs":
        return search_docs(query=args.get("query", ""))
    return {"error": f"Unknown tool: {name}"}
