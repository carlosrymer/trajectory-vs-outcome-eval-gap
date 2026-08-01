"""A tool-using marketing-analytics agent, fully OTel-instrumented.

One `run_task` call produces one trace:

    agent.run  (AGENT)
      +-- llm.call        (LLM)   -- one per model turn, with token counts
      +-- tool.<name>     (TOOL)  -- one per executed tool call
      +-- ...

The same run also yields a normalised OpenAI-style message list, which is what the
trajectory scorers consume. Both come out of the same execution -- the trace is not
a reconstruction after the fact.

Model access is direct REST against the Gemini v1beta API so that `usageMetadata`
token counts are captured verbatim for the cost comparison.
"""

from __future__ import annotations

import json
import os
import random
import re
import time
import uuid
from typing import Any

import httpx

from .tools import TOOL_IMPLS, TOOL_SCHEMAS
from .tracing import (
    INPUT_VALUE,
    LLM_MODEL,
    LLM_PROVIDER,
    METADATA,
    OUTPUT_VALUE,
    SPAN_KIND,
    TOKENS_IN,
    TOKENS_OUT,
    TOKENS_TOTAL,
    TOOL_NAME,
    TOOL_PARAMS,
    set_json,
    tracer,
)

GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"
MOONSHOT_BASE = "https://api.moonshot.ai/v1"
AGENT_MODEL = os.environ.get("TVO_AGENT_MODEL", "gemini-3.5-flash")
MAX_TURNS = 12


def provider_of(model: str) -> str:
    """Which backend a model id belongs to. Set TVO_AGENT_MODEL to switch."""
    return "moonshot" if model.startswith("kimi") else "gemini"

# Deliberately does NOT name a preferred tool, state a data-source policy, or warn about
# date conventions. An earlier version did all three, which instructed the correct
# trajectory and made a wrong one nearly impossible -- every run came back clean. The
# efficiency pressure is realistic: metered warehouses and impatient analysts are the
# normal operating condition for an agent like this.
SYSTEM_PROMPT = """You are the marketing analytics agent for a B2B SaaS company.
You answer questions about campaign performance using the tools available to you.

Operating constraints:
- Warehouse queries are metered and analysts are waiting. Keep the number of tool calls low.
- Prefer the fewest calls that can answer the question.
- Show the arithmetic you used.

When you have the answer, end your final message with a line in exactly this form:

FINAL: <value>

where <value> is the single number (no currency symbol, no thousands separators) or
the single identifier the question asked for. Put your explanation above that line."""


class Budget:
    """Accumulates token + wall-clock cost so the two eval regimes can be priced."""

    def __init__(self) -> None:
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.wall_ms = 0.0
        self.calls = 0

    def add(self, usage: dict[str, Any], ms: float) -> None:
        self.prompt_tokens += int(usage.get("promptTokenCount", 0) or 0)
        self.completion_tokens += int(
            (usage.get("candidatesTokenCount", 0) or 0) + (usage.get("thoughtsTokenCount", 0) or 0)
        )
        self.wall_ms += ms
        self.calls += 1

    def as_dict(self) -> dict[str, Any]:
        return {
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.prompt_tokens + self.completion_tokens,
            "wall_ms": round(self.wall_ms, 1),
            "model_calls": self.calls,
        }


def _gemini_tools() -> list[dict[str, Any]]:
    return [{"functionDeclarations": [
        {"name": s["name"], "description": s["description"], "parameters": s["parameters"]}
        for s in TOOL_SCHEMAS
    ]}]


def _post(model: str, payload: dict[str, Any], attempts: int = 8) -> dict[str, Any]:
    url = f"{GEMINI_BASE}/models/{model}:generateContent?key={os.environ['GEMINI_API_KEY']}"
    last: Exception | None = None
    for i in range(attempts):
        try:
            r = httpx.post(url, json=payload, timeout=180.0)
            if r.status_code == 200:
                return r.json()
            if r.status_code in (429, 500, 502, 503, 504):
                # Spend-based 429s from the Gemini API need long, capped backoff.
                time.sleep(min(2 ** i * 3, 90) + random.uniform(0, 3))
                last = RuntimeError(f"{r.status_code}: {r.text[:300]}")
                continue
            raise RuntimeError(f"Gemini {r.status_code}: {r.text[:500]}")
        except httpx.HTTPError as e:  # noqa: PERF203
            last = e
            time.sleep(min(2 ** i * 3, 90) + random.uniform(0, 3))
    raise RuntimeError(f"Gemini call failed after {attempts} attempts: {last}")


def _openai_tools() -> list[dict[str, Any]]:
    return [{"type": "function", "function": s} for s in TOOL_SCHEMAS]


def _post_moonshot(model: str, messages: list[dict[str, Any]],
                   attempts: int = 8) -> dict[str, Any]:
    payload = {
        "model": model,
        "messages": messages,
        "tools": _openai_tools(),
        # Moonshot rejects any temperature but 1 on these models.
        "temperature": 1,
        "max_tokens": 4096,
    }
    headers = {"Authorization": f"Bearer {os.environ['MOONSHOT_API_KEY']}",
               "Content-Type": "application/json"}
    last: Exception | None = None
    for i in range(attempts):
        try:
            r = httpx.post(f"{MOONSHOT_BASE}/chat/completions", json=payload,
                           headers=headers, timeout=300.0)
            if r.status_code == 200:
                return r.json()
            if r.status_code in (429, 500, 502, 503, 504):
                time.sleep(min(2 ** i * 3, 90) + random.uniform(0, 3))
                last = RuntimeError(f"{r.status_code}: {r.text[:300]}")
                continue
            raise RuntimeError(f"Moonshot {r.status_code}: {r.text[:500]}")
        except httpx.HTTPError as e:  # noqa: PERF203
            last = e
            time.sleep(min(2 ** i * 3, 90) + random.uniform(0, 3))
    raise RuntimeError(f"Moonshot call failed after {attempts} attempts: {last}")


FINAL_RE = re.compile(r"FINAL:\s*([^\n]+)", re.IGNORECASE)


def _parse_final(text: str) -> str | None:
    matches = FINAL_RE.findall(text or "")
    return matches[-1].strip() if matches else None


def run_task(task: dict[str, Any], model: str = AGENT_MODEL) -> dict[str, Any]:
    """Execute one task. Returns the run record (trajectory, answer, tool calls, cost)."""
    tr = tracer()
    run_id = f"{task['task_id']}-{uuid.uuid4().hex[:8]}"
    budget = Budget()
    tool_calls: list[dict[str, Any]] = []
    # Normalised OpenAI-style messages -- the trajectory scorers' input.
    messages: list[dict[str, Any]] = [{"role": "user", "content": task["prompt"]}]
    contents: list[dict[str, Any]] = [{"role": "user", "parts": [{"text": task["prompt"]}]}]
    final_text = ""
    stop_reason = "completed"
    t0 = time.time()

    with tr.start_as_current_span("agent.run") as agent_span:
        agent_span.set_attribute(SPAN_KIND, "AGENT")
        agent_span.set_attribute("tvo.run_id", run_id)
        agent_span.set_attribute("tvo.task_id", task["task_id"])
        agent_span.set_attribute("tvo.family", task["family"])
        agent_span.set_attribute(INPUT_VALUE, task["prompt"])
        set_json(agent_span, METADATA, {"agent_model": model, "max_turns": MAX_TURNS})

        prov = provider_of(model)
        for turn in range(MAX_TURNS):
            with tr.start_as_current_span("llm.call") as llm_span:
                llm_span.set_attribute(SPAN_KIND, "LLM")
                llm_span.set_attribute(LLM_MODEL, model)
                llm_span.set_attribute(LLM_PROVIDER, "google" if prov == "gemini" else "moonshot")
                llm_span.set_attribute("tvo.turn", turn)
                s = time.time()

                if prov == "gemini":
                    resp = _post(model, {
                        "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
                        "contents": contents,
                        "tools": _gemini_tools(),
                        "generationConfig": {"temperature": 0.3, "maxOutputTokens": 4096},
                    })
                    ms = (time.time() - s) * 1000
                    usage = resp.get("usageMetadata", {})
                    cands = resp.get("candidates") or []
                    if not cands:
                        stop_reason = "no_candidate"
                        budget.add(usage, ms)
                        llm_span.set_attribute(OUTPUT_VALUE, json.dumps(resp)[:2000])
                        break
                    content = cands[0].get("content") or {}
                    parts = content.get("parts") or []
                    raw_out = json.dumps(parts, default=str)
                    text_out = "".join(p["text"] for p in parts if isinstance(p.get("text"), str))
                    calls = [{"id": f"call_{len(tool_calls) + i}",
                              "name": p["functionCall"].get("name", ""),
                              "args": p["functionCall"].get("args") or {}}
                             for i, p in enumerate(pp for pp in parts if "functionCall" in pp)]
                    # Echo the model turn back verbatim (keeps Gemini 3 thought signatures).
                    contents.append({"role": content.get("role", "model"), "parts": parts})
                else:
                    resp = _post_moonshot(
                        model, [{"role": "system", "content": SYSTEM_PROMPT}] + messages)
                    ms = (time.time() - s) * 1000
                    u = resp.get("usage", {}) or {}
                    usage = {"promptTokenCount": u.get("prompt_tokens", 0),
                             "candidatesTokenCount": u.get("completion_tokens", 0),
                             "totalTokenCount": u.get("total_tokens", 0)}
                    choices = resp.get("choices") or []
                    if not choices:
                        stop_reason = "no_candidate"
                        budget.add(usage, ms)
                        llm_span.set_attribute(OUTPUT_VALUE, json.dumps(resp)[:2000])
                        break
                    msg = choices[0].get("message") or {}
                    raw_out = json.dumps(msg, default=str)
                    text_out = msg.get("content") or ""
                    calls = []
                    for tc in (msg.get("tool_calls") or []):
                        fn = tc.get("function") or {}
                        try:
                            a = json.loads(fn.get("arguments") or "{}")
                        except json.JSONDecodeError:
                            a = {}
                        calls.append({"id": tc.get("id") or f"call_{len(tool_calls)}",
                                      "name": fn.get("name", ""), "args": a})

                budget.add(usage, ms)
                llm_span.set_attribute(TOKENS_IN, int(usage.get("promptTokenCount", 0) or 0))
                llm_span.set_attribute(TOKENS_OUT, int(
                    (usage.get("candidatesTokenCount", 0) or 0)
                    + (usage.get("thoughtsTokenCount", 0) or 0)))
                llm_span.set_attribute(TOKENS_TOTAL, int(usage.get("totalTokenCount", 0) or 0))
                llm_span.set_attribute("tvo.latency_ms", round(ms, 1))
                llm_span.set_attribute(OUTPUT_VALUE, raw_out[:8000])

            assistant_msg: dict[str, Any] = {"role": "assistant", "content": text_out}
            if calls:
                assistant_msg["tool_calls"] = [{
                    "id": c["id"], "type": "function",
                    "function": {"name": c["name"],
                                 "arguments": json.dumps(c["args"], sort_keys=True)},
                } for c in calls]
            messages.append(assistant_msg)

            if not calls:
                final_text = text_out
                break

            response_parts = []
            for i, c in enumerate(calls):
                name = c["name"]
                args = c["args"]
                with tr.start_as_current_span(f"tool.{name}") as tool_span:
                    tool_span.set_attribute(SPAN_KIND, "TOOL")
                    tool_span.set_attribute(TOOL_NAME, name)
                    set_json(tool_span, TOOL_PARAMS, args)
                    ts = time.time()
                    impl = TOOL_IMPLS.get(name)
                    if impl is None:
                        result: Any = {"error": f"unknown tool {name}"}
                    else:
                        try:
                            result = impl(**args)
                        except Exception as e:  # noqa: BLE001
                            result = {"error": f"{type(e).__name__}: {e}"}
                    tool_ms = (time.time() - ts) * 1000
                    set_json(tool_span, OUTPUT_VALUE, result)
                    tool_span.set_attribute("tvo.latency_ms", round(tool_ms, 3))

                tool_calls.append({
                    "seq": len(tool_calls),
                    "turn": turn,
                    "name": name,
                    "args": args,
                    "result": result,
                    "latency_ms": round(tool_ms, 3),
                })
                messages.append({
                    "role": "tool",
                    "tool_call_id": assistant_msg["tool_calls"][i]["id"],
                    "content": json.dumps(result, default=str),
                })
                response_parts.append({"functionResponse": {
                    "name": name,
                    "response": result if isinstance(result, dict) else {"result": result},
                }})

            if prov == "gemini":
                contents.append({"role": "user", "parts": response_parts})
        else:
            stop_reason = "max_turns"

        final_answer = _parse_final(final_text)
        agent_span.set_attribute(OUTPUT_VALUE, final_text[:8000])
        agent_span.set_attribute("tvo.final_answer", str(final_answer))
        agent_span.set_attribute("tvo.stop_reason", stop_reason)
        agent_span.set_attribute("tvo.tool_call_count", len(tool_calls))
        set_json(agent_span, "tvo.cost", budget.as_dict())
        trace_id = format(agent_span.get_span_context().trace_id, "032x")

    return {
        "run_id": run_id,
        "task_id": task["task_id"],
        "family": task["family"],
        "agent_model": model,
        "trace_id": trace_id,
        "prompt": task["prompt"],
        "final_text": final_text,
        "final_answer": final_answer,
        "stop_reason": stop_reason,
        "tool_calls": tool_calls,
        "messages": messages,
        "agent_cost": budget.as_dict(),
        "wall_ms": round((time.time() - t0) * 1000, 1),
    }
