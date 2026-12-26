import argparse
import sys

from agent.approval import print_review_and_approve
from agent.investigator import investigate
from app.trigger import BUGS, trigger_bug


def main() -> int:
    parser = argparse.ArgumentParser(description="Investigate local backend incidents with a read-only AI agent.")
    parser.add_argument("--list", action="store_true", help="List all 15 injectable bugs.")
    parser.add_argument("--bug", type=str, help="Trigger a known bug by ID and investigate it.")
    parser.add_argument("--ticket", type=str, help="Investigate a custom ticket against the current logs/DB.")
    parser.add_argument("--trigger-only", action="store_true", help="Only trigger the bug and write logs/DB without calling the LLM.")
    parser.add_argument("--model", type=str, default=None, help="Override LLM_MODEL from environment.")
    parser.add_argument("--yes", action="store_true", help="Skip interactive approval prompt.")
    args = parser.parse_args()

    if args.list:
        for bug_id, meta in BUGS.items():
            print(f"{bug_id:26s} [{meta['category']:6s}]  {meta['ticket']}")
        return 0

    if not args.bug and not args.ticket:
        parser.print_help()
        return 1

    bug_label = args.bug or "custom"
    ticket = args.ticket

    if args.bug:
        info = trigger_bug(args.bug)
        print(f"Triggered '{args.bug}' -> HTTP status codes: {info['status_codes']}")
        ticket = ticket or info["ticket"]
        if args.trigger_only:
            print(f"Ticket: {ticket}")
            print("Inspect data/app.log and data/app.db to see what happened.")
            return 0

    result = investigate(ticket=ticket, model=args.model)
    print_review_and_approve(bug_label, result, auto_approve=args.yes)
    return 0


if __name__ == "__main__":
    sys.exit(main())
