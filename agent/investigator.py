import json
import os
import re
import time
from typing import Any, Optional

import httpx
from dotenv import load_dotenv

from agent.prompts import DEFAULT_SYSTEM_PROMPT
from agent.tools import TOOL_SCHEMAS, run_tool, verify_evidence

load_dotenv()


def _extract_json(text: str) -> dict[str, Any]:
    text = (text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        return json.loads(text[start : end + 1])
    return json.loads(text)


def _estimate_cost(prompt_tokens: int, completion_tokens: int) -> float:
    in_rate = float(os.getenv("LLM_INPUT_COST_PER_1M", "0.15"))
    out_rate = float(os.getenv("LLM_OUTPUT_COST_PER_1M", "0.60"))
    return round((prompt_tokens / 1_000_000) * in_rate + (completion_tokens / 1_000_000) * out_rate, 6)


def investigate(
    ticket: str,
    system_prompt: Optional[str] = None,
    model: Optional[str] = None,
    base_url: Optional[str] = None,
    api_key: Optional[str] = None,
    max_steps: int = 8,
    timeout: float = 60.0,
) -> dict[str, Any]:
    api_key = api_key or os.getenv("LLM_API_KEY", "").strip()
    base_url = (base_url or os.getenv("LLM_BASE_URL", "https://api.openai.com/v1")).rstrip("/")
    model = model or os.getenv("LLM_MODEL", "gpt-4o-mini")

    if not api_key:
        raise RuntimeError(
            "LLM_API_KEY is not set. Copy .env.example to .env and add your API key (or set LLM_API_KEY)."
        )

    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system_prompt or DEFAULT_SYSTEM_PROMPT},
        {"role": "user", "content": f"Customer ticket:\n{ticket}"},
    ]

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    tool_trace = []
    prompt_tokens = 0
    completion_tokens = 0
    t0 = time.perf_counter()
    final_text = ""

    with httpx.Client(timeout=timeout) as client:
        for _ in range(max_steps):
            payload = {
                "model": model,
                "messages": messages,
                "tools": TOOL_SCHEMAS,
                "temperature": 0,
            }
            resp = client.post(f"{base_url}/chat/completions", headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()

            usage = data.get("usage") or {}
            prompt_tokens += int(usage.get("prompt_tokens") or 0)
            completion_tokens += int(usage.get("completion_tokens") or 0)

            msg = data["choices"][0]["message"]
            tool_calls = msg.get("tool_calls") or []

            if not tool_calls:
                final_text = msg.get("content") or ""
                break

            messages.append(msg)
            for tc in tool_calls:
                fn_name = tc["function"]["name"]
                raw_args = tc["function"].get("arguments") or "{}"
                try:
                    fn_args = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
                except json.JSONDecodeError:
                    fn_args = {}

                result = run_tool(fn_name, fn_args)
                tool_trace.append({"tool": fn_name, "args": fn_args, "result_preview": str(result)[:300]})
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc["id"],
                        "content": json.dumps(result),
                    }
                )

    elapsed_s = round(time.perf_counter() - t0, 2)

    try:
        diagnosis = _extract_json(final_text)
    except Exception:
        diagnosis = {
            "root_cause_id": "parse_error",
            "summary": final_text[:500] or "Model did not return valid JSON.",
            "confidence": "low",
            "evidence": [],
            "rejected_hypotheses": [],
            "suggested_fix": "",
            "customer_reply": "",
            "needs_more_info": [],
        }

    verification = verify_evidence(diagnosis.get("evidence", []))

    return {
        "ticket": ticket,
        "model": model,
        "diagnosis": diagnosis,
        "verification": verification,
        "tool_trace": tool_trace,
        "metrics": {
            "elapsed_s": elapsed_s,
            "steps": len(tool_trace),
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "cost_usd": _estimate_cost(prompt_tokens, completion_tokens),
        },
    }
