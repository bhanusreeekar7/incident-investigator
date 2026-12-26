# incident-investigator

A small Python troubleshooting agent I built to practice AI-assisted incident investigation.

It comes with a tiny FastAPI + SQLite billing API that has 15 reproducible bugs you can trigger locally (slow SQL, expired JWT, CORS errors, bad env vars, a credit race condition, API 500s, etc.). The agent investigates using four read-only tools, prints the evidence it found, and waits for human approval before writing an engineering escalation and a KB article.

## How it works

1. `app/trigger.py` resets the local SQLite database and `data/app.log`, turns on a bug via `BUG_ID`, and sends the failing request(s) to the FastAPI app.
2. `agent/investigator.py` runs a plain tool-calling loop (over `httpx`, no agent framework) with four read-only tools:
   - `read_logs` — filters JSON lines in `data/app.log`
   - `query_db` — runs `SELECT` queries against SQLite opened in read-only URI mode (`mode=ro`)
   - `search_code` — greps `app/*.py`
   - `search_docs` — searches `docs/` (including previously approved KB articles)
3. `agent/tools.py` checks that any cited log ID or file path actually exists before showing the diagnosis.
4. `agent/approval.py` displays the root cause and evidence and asks `[a]pprove / [r]eject`. On approval, it saves `outputs/escalation_<bug>.md` and `outputs/kb_<bug>.md`.

## The 15 injected bugs

- **Auth:** `expired_jwt`, `malformed_auth_header`, `wrong_rbac_role`
- **SQL / Data:** `slow_sql`, `balance_race_condition`, `missing_subscription_row`
- **HTTP / Config:** `cors_blocked`, `bad_env_var`, `rate_limit_429`
- **App logic:** `api_500_none_crash`, `duplicate_webhook`, `stale_cache`
- **Tricky cases:** `timezone_expiry`, `misleading_auth_ticket` (customer blames JWT, logs show CORS), `insufficient_evidence` (no useful logs, agent should escalate instead of guessing)

## Setup

```bash
pip install -r requirements.txt
cp .env.example .env
# add your OpenAI / Gemini / Groq / Ollama credentials in .env
```

## Usage

List all bugs:
```bash
python cli.py --list
```

Trigger a bug and run the agent:
```bash
python cli.py --bug expired_jwt
```

Trigger a bug without calling an LLM (useful if you want to inspect `data/app.log` and `data/app.db` manually):
```bash
python cli.py --bug balance_race_condition --trigger-only
```

Run tests (verifies all 15 bugs reproduce and read-only SQL checks work):
```bash
pytest -q
```

## Related repo

The evaluation harness that benchmarks this agent across all 15 bugs (accuracy, false diagnoses, latency, cost, and prompt iterations) is in [incident-eval](https://github.com/bhanusreeekar7/incident-eval).
