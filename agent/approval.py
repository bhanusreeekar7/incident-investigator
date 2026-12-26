from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.db import ROOT_DIR

OUTPUTS_DIR = ROOT_DIR / "outputs"
KB_DOCS_DIR = ROOT_DIR / "docs" / "kb"


def format_escalation_md(bug_id: str, result: dict[str, Any]) -> str:
    diag = result["diagnosis"]
    evidence_lines = [
        f"- **[{e.get('source', '?')}]** `{e.get('ref', '')}`: {e.get('detail', '')}"
        for e in diag.get("evidence", [])
    ]
    rejected_lines = [f"- {h}" for h in diag.get("rejected_hypotheses", [])]
    missing_lines = [f"- {m}" for m in diag.get("needs_more_info", [])]

    parts = [
        f"# Engineering Escalation: {bug_id}",
        "",
        f"- **Date (UTC):** {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M')}",
        f"- **Root Cause ID:** `{diag.get('root_cause_id', 'unknown')}`",
        f"- **Confidence:** {diag.get('confidence', 'unknown')}",
        f"- **Evidence Check:** {'PASS' if result['verification']['all_valid'] else 'NEEDS REVIEW'}",
        "",
        "## Customer Report",
        result["ticket"],
        "",
        "## Summary",
        diag.get("summary", ""),
        "",
        "## Verified Evidence",
        *(evidence_lines or ["- None recorded"]),
        "",
        "## Ruled-Out Hypotheses",
        *(rejected_lines or ["- None"]),
        "",
        "## Suggested Fix",
        diag.get("suggested_fix", "N/A"),
    ]

    if missing_lines:
        parts.extend(["", "## Missing Info Needed", *missing_lines])

    return "\n".join(parts) + "\n"


def format_kb_md(bug_id: str, result: dict[str, Any]) -> str:
    diag = result["diagnosis"]
    evidence_lines = [
        f"- `{e.get('source', '')}` / `{e.get('ref', '')}` — {e.get('detail', '')}"
        for e in diag.get("evidence", [])
    ]
    return "\n".join(
        [
            f"# KB: {diag.get('root_cause_id', bug_id)}",
            "",
            "## Symptom",
            result["ticket"],
            "",
            "## Root Cause",
            diag.get("summary", ""),
            "",
            "## How to Verify",
            *(evidence_lines or ["- Inspect data/app.log and relevant SQLite tables"]),
            "",
            "## Resolution",
            diag.get("suggested_fix", ""),
            "",
            "## Customer Reply Template",
            diag.get("customer_reply", ""),
            "",
        ]
    )


def save_approved_artifacts(
    bug_id: str,
    result: dict[str, Any],
    outputs_dir: Path = OUTPUTS_DIR,
    save_to_docs_kb: bool = True,
) -> dict[str, Path]:
    outputs_dir.mkdir(parents=True, exist_ok=True)
    esc_path = outputs_dir / f"escalation_{bug_id}.md"
    kb_path = outputs_dir / f"kb_{bug_id}.md"

    esc_path.write_text(format_escalation_md(bug_id, result), encoding="utf-8")
    kb_content = format_kb_md(bug_id, result)
    kb_path.write_text(kb_content, encoding="utf-8")

    saved = {"escalation": esc_path, "kb": kb_path}
    if save_to_docs_kb:
        KB_DOCS_DIR.mkdir(parents=True, exist_ok=True)
        doc_kb = KB_DOCS_DIR / f"{bug_id}.md"
        doc_kb.write_text(kb_content, encoding="utf-8")
        saved["docs_kb"] = doc_kb

    return saved


def print_review_and_approve(bug_id: str, result: dict[str, Any], auto_approve: bool = False) -> bool:
    diag = result["diagnosis"]
    ver = result["verification"]
    metrics = result["metrics"]

    print("\n" + "=" * 60)
    print(f"Ticket:     {result['ticket']}")
    print(f"Root cause: {diag.get('root_cause_id')} (confidence: {diag.get('confidence')})")
    print(f"Summary:    {diag.get('summary')}")
    print(f"Stats:      {metrics['steps']} tool calls | {metrics['elapsed_s']}s | ${metrics['cost_usd']}")
    print("-" * 60)
    print("Cited evidence:")
    for item in diag.get("evidence", []):
        print(f"  [{item.get('source')}] {item.get('ref')} -> {item.get('detail')}")

    if not ver["all_valid"]:
        print("\nWARNING: Evidence check found issues:")
        for issue in ver["issues"]:
            print(f"  - {issue}")
        if not diag.get("evidence"):
            print("  - Agent did not cite any evidence.")

    print("=" * 60)

    if auto_approve:
        approved = True
    else:
        choice = input("Approve and write escalation + KB article? [a]pprove / [r]eject: ").strip().lower()
        approved = choice in ("a", "approve", "y", "yes")

    if approved:
        paths = save_approved_artifacts(bug_id, result)
        print(f"Saved escalation -> {paths['escalation']}")
        print(f"Saved KB article -> {paths['kb']}")
    else:
        print("Rejected. Nothing written.")

    return approved
