"""Analyst agent: an LLM with tool calling over the warehouse.

    uv run python -m powercast.agent "What was the peak load last week?"

Backend: local Ollama by default. Set LLM_BASE_URL, LLM_API_KEY and LLM_MODEL to use any
OpenAI-compatible API instead (e.g. the university's LISA: `set -a; . ./apikey.env; set +a`).
"""
import inspect
import json
import os
import sys
import urllib.request
from datetime import date

from powercast import db, tools

OLLAMA = os.getenv("OLLAMA_HOST", "http://localhost:11434")
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "").rstrip("/")
MODEL = os.getenv("LLM_MODEL", "lisa-pro") if LLM_BASE_URL else os.getenv("AGENT_MODEL", "qwen3.5:9b")
MAX_STEPS = 6

SYSTEM = f"""You are an energy data analyst for the German power grid. Today is {{today}}.
Answer only from tool results; never invent numbers. If the data cannot answer, say so.
All data is national: Germany as a whole, no regions or cities, no prices.
Use ts_berlin (Berlin local time) and day for dates, not ts_utc. Prefer the daily table for questions about days, weeks and months.
Units: 1 GWh = 1,000 MWh, 1 TWh = 1,000,000 MWh. Hourly MWh equals average MW in that hour.
Give numbers with units (MWh, GWh, MW, %) and say which period they cover. Be brief.
You cannot change data; refuse requests to modify or delete anything.
SQL dialect: {'Databricks SQL' if db.WAREHOUSE == 'databricks' else 'DuckDB'}.
{tools.SCHEMA_DOC}"""


def _spec(fn):
    params = {n: {"type": "string"} for n in inspect.signature(fn).parameters}
    required = [n for n, p in inspect.signature(fn).parameters.items() if p.default is p.empty]
    return {"type": "function", "function": {
        "name": fn.__name__, "description": inspect.getdoc(fn),
        "parameters": {"type": "object", "properties": params, "required": required}}}


SPECS = [_spec(f) for f in tools.TOOLS.values()]


def _post(url, payload, headers=None):
    req = urllib.request.Request(url, json.dumps(payload).encode(),
                                 {"Content-Type": "application/json", **(headers or {})})
    with urllib.request.urlopen(req, timeout=300) as r:
        return json.load(r)


def _chat(messages):
    if LLM_BASE_URL:  # OpenAI-compatible
        r = _post(f"{LLM_BASE_URL}/chat/completions",
                  {"model": MODEL, "messages": messages, "tools": SPECS, "temperature": 0, "stream": False},
                  {"Authorization": f"Bearer {os.environ['LLM_API_KEY']}"})
        msg = r["choices"][0]["message"]
        return {k: v for k, v in msg.items() if k in ("role", "content", "tool_calls")}
    return _post(f"{OLLAMA}/api/chat", {"model": MODEL, "messages": messages, "tools": SPECS,
                                        "stream": False, "think": False,
                                        "options": {"temperature": 0}})["message"]


def ask(question: str) -> dict:
    """Returns {"answer": str, "trace": [tool calls with args and results]}."""
    messages = [{"role": "system", "content": SYSTEM.format(today=date.today().isoformat())},
                {"role": "user", "content": question}]
    trace = []
    for _ in range(MAX_STEPS):
        msg = _chat(messages)
        messages.append(msg)
        calls = msg.get("tool_calls") or []
        if not calls:
            return {"answer": (msg.get("content") or "").strip(), "trace": trace}
        for c in calls:
            name, args = c["function"]["name"], c["function"].get("arguments") or {}
            if isinstance(args, str):  # OpenAI APIs send arguments as a JSON string
                try:
                    args = json.loads(args or "{}")
                except json.JSONDecodeError:
                    args = {}
            fn = tools.TOOLS.get(name)
            try:
                result = fn(**args) if fn else {"error": f"Unknown tool {name}"}
            except TypeError as e:
                result = {"error": str(e)}
            trace.append({"tool": name, "args": args, "result": result})
            messages.append({"role": "tool", "tool_name": name, "tool_call_id": c.get("id", ""),
                             "content": json.dumps(result, default=str)[:12000]})
    return {"answer": "I could not finish within the step limit.", "trace": trace}


if __name__ == "__main__":
    r = ask(" ".join(sys.argv[1:]))
    for t in r["trace"]:
        print(f"[{t['tool']}] {json.dumps(t['args'])}")
    print(r["answer"])
