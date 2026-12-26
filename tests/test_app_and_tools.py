from pathlib import Path

import pytest

from agent.approval import save_approved_artifacts
from agent.tools import query_db, read_logs, search_code, search_docs, verify_evidence
from app.trigger import BUGS, trigger_bug


@pytest.mark.parametrize("bug_id", list(BUGS.keys()))
def test_all_bugs_trigger_and_produce_state(bug_id):
    info = trigger_bug(bug_id)
    assert info["bug_id"] == bug_id
    assert len(info["status_codes"]) >= 1
    logs = read_logs()
    assert logs["count"] >= 1


def test_sql_tool_is_strictly_read_only():
    trigger_bug("expired_jwt")
    ok = query_db("SELECT id, email, role FROM users ORDER BY id")
    assert ok["row_count"] == 5

    for bad_sql in [
        "DELETE FROM users",
        "DROP TABLE users",
        "UPDATE users SET role = 'admin' WHERE id = 2",
        "INSERT INTO users (id, email, role) VALUES (99, 'x@y.z', 'admin')",
        "SELECT 1; DROP TABLE users",
    ]:
        res = query_db(bad_sql)
        assert "error" in res


def test_code_and_doc_search():
    code_hits = search_code("ALLOWED_ORIGINS")
    assert len(code_hits["hits"]) >= 1
    doc_hits = search_docs("429")
    assert len(doc_hits["hits"]) >= 1


def test_race_condition_actually_miscomputes_balance():
    trigger_bug("balance_race_condition")
    row = query_db("SELECT credits FROM users WHERE id = 1")["rows"][0]
    # Started at 100, deducted 40 twice concurrently -> race condition leaves 60 instead of 20
    assert row["credits"] == 60


def test_slow_sql_returns_504():
    info = trigger_bug("slow_sql")
    assert info["status_codes"] == [504]


def test_evidence_verifier_catches_fake_refs():
    trigger_bug("expired_jwt")
    good = verify_evidence(
        [
            {"source": "log", "ref": "log_0001", "detail": "jwt_expired"},
            {"source": "code", "ref": "app/server.py:72", "detail": "decode_auth"},
        ]
    )
    assert good["all_valid"] is True

    bad = verify_evidence(
        [
            {"source": "log", "ref": "log_9999", "detail": "made up log"},
            {"source": "code", "ref": "app/does_not_exist.py:1", "detail": "fake file"},
        ]
    )
    assert bad["all_valid"] is False
    assert len(bad["issues"]) == 2


def test_approval_saves_escalation_and_kb(tmp_path: Path):
    trigger_bug("cors_blocked")
    fake_result = {
        "ticket": BUGS["cors_blocked"]["ticket"],
        "diagnosis": {
            "root_cause_id": "cors_blocked",
            "summary": "Origin https://app.acme.io is not in ALLOWED_ORIGINS.",
            "confidence": "high",
            "evidence": [{"source": "log", "ref": "log_0001", "detail": "cors_origin_blocked"}],
            "rejected_hypotheses": ["JWT expired"],
            "suggested_fix": "Add https://app.acme.io to ALLOWED_ORIGINS in app/server.py.",
            "customer_reply": "Your frontend origin isn't allowlisted yet; we're adding it now.",
            "needs_more_info": [],
        },
        "verification": {"all_valid": True, "checked": [], "issues": []},
        "metrics": {"elapsed_s": 1.2, "steps": 2, "prompt_tokens": 500, "completion_tokens": 120, "cost_usd": 0.0001},
    }
    paths = save_approved_artifacts("cors_blocked", fake_result, outputs_dir=tmp_path, save_to_docs_kb=False)
    assert paths["escalation"].exists()
    assert paths["kb"].exists()
    assert "ALLOWED_ORIGINS" in paths["escalation"].read_text(encoding="utf-8")
