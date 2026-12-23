"""Optional background reviewer: after a chat goes idle, a model distils lessons/preferences into memories."""
from __future__ import annotations

import asyncio
import time
from typing import Any

from . import config, llm, memories, store, tools
from .llm import stream_completion

DEFAULT_IDLE_SECONDS = 60
MEMORY_TOOLS = ("add_memory", "edit_memory", "remove_memory", "list_memories", "search_memories", "get_memory")
_timers: dict[str, asyncio.TimerHandle] = {}
_reviewed: dict[str, int] = {}   # conv_id -> last message id already reviewed
_tasks: set[asyncio.Task] = set()   # keeps running reviews referenced

SYSTEM = (
    "You review a finished chat between a user and an AI assistant that builds and runs ComfyUI image/video workflows. "
    "Look for compact, dense, durable lessons learned that would help FUTURE image/video generation projects "
    "(what worked or failed, good models/settings/workflows, pitfalls) and for the user's stated preferences. "
    "You are shown all existing memories in full, each with the date it was added and last modified (use the dates to judge what may be outdated): never duplicate one; use edit_memory to refine or remove_memory to drop a wrong/obsolete one. "
    "Keep the memory list lean: whenever you deem it necessary (overlapping, redundant, outdated, too long or low-value entries), prune with remove_memory or merge related memories into one dense entry with edit_memory plus remove_memory. "
    "Each memory must be one or two self-contained sentences. Skip secrets, one-off details and anything trivial. "
    "If there is nothing worth remembering, make no tool calls and reply 'nothing'."
)

FULL_TASK = (
    "[Memory review task - this is an automated message from the system, not from the user.] The conversation above has now gone idle. "
    "Stop working on it and do not reply to the user. For this step you only have the memory tools "
    "(add_memory, edit_memory, remove_memory, list_memories, search_memories, get_memory); every other tool is unavailable. "
    "Review the whole conversation above and look for compact, dense, durable lessons learned that would help FUTURE image/video generation projects "
    "(what worked or failed, good models/settings/workflows, pitfalls) and for the user's stated preferences. "
    "Your memories are listed below in full, each with the date it was added and last modified (use the dates to judge what may be outdated): never duplicate one; "
    "use edit_memory to refine or remove_memory to drop a wrong/obsolete one. "
    "Keep the memory list lean: whenever you deem it necessary (overlapping, redundant, outdated, too long or low-value entries), prune with remove_memory or merge related memories into one dense entry with edit_memory plus remove_memory. "
    "Each memory must be one or two self-contained sentences. Skip secrets, one-off details and anything trivial. "
    "If there is nothing worth remembering, make no tool calls and reply 'nothing'."
)


def cancel(conv_id: str) -> None:
    h = _timers.pop(conv_id, None)
    if h:
        h.cancel()


def forget(conv_id: str) -> None:
    """Drop state of a deleted chat."""
    cancel(conv_id)
    _reviewed.pop(conv_id, None)


async def _review_quiet(conv_id: str, ep: dict[str, Any]) -> None:
    try:
        await review(conv_id, ep)
    except Exception as e:   # background work: never leave an unretrieved task exception
        print(f"[for-dummies] memory review of {conv_id} failed: {type(e).__name__}: {e}")


def _start(conv_id: str, ep: dict[str, Any]) -> None:
    t = asyncio.ensure_future(_review_quiet(conv_id, ep))
    _tasks.add(t)
    t.add_done_callback(_tasks.discard)


def schedule(conv_id: str, ep: dict[str, Any], delay: float | None = None) -> None:
    """(Re)start the idle countdown for a conversation."""
    cancel(conv_id)
    s = config.load_settings()
    if not s.get("auto_review_memories") or not s.get("memories_enabled", True):
        return
    if delay is None:
        delay = max(5, int(s.get("memory_review_idle") or DEFAULT_IDLE_SECONDS))
    _timers[conv_id] = asyncio.get_running_loop().call_later(delay, _start, conv_id, ep)


def _transcript(cid: str) -> tuple[str, int]:
    lines, last = [], 0
    for m in store.get_messages(cid):
        r = m["role"]
        if r in ("review", "memory_update", "tools_update", "model_switch"):
            continue
        last = m["id"]
        t = (m.get("text") or "").strip()
        if r == "user":
            lines.append("USER: " + t[:1500])
        elif r == "assistant":
            calls = ", ".join(c["name"] for c in m.get("tool_calls") or [])
            if t or calls:
                lines.append("ASSISTANT: " + t[:1500] + (f" [tools: {calls}]" if calls else ""))
        elif r == "tool":
            lines.append(f"TOOL {m.get('name')}{' (error)' if m.get('is_error') else ''}: " + t[:400])
    return "\n".join(lines)[-30000:], last


async def review(conv_id: str, ep: dict[str, Any]) -> list[str]:
    """Run one review pass; returns a log of memory changes. Safe to call directly (also used for testing)."""
    _timers.pop(conv_id, None)
    s = config.load_settings()
    if not s.get("memories_enabled", True) or store.get_conversation(conv_id) is None:
        return []
    tail = [m for m in store.get_messages(conv_id) if m["role"] not in ("review", "memory_update", "tools_update", "model_switch")]
    if tail and tail[-1]["role"] == "error":   # stopped or failed turn: nothing trustworthy to learn from
        return []
    text, last = _transcript(conv_id)
    if not text or _reviewed.get(conv_id) == last:
        return []
    _reviewed[conv_id] = last
    rid = s.get("memory_reviewer_endpoint") or ""
    ep = (config.get_endpoint(rid) if rid else None) or ep
    ep = await llm.with_limits(llm.minimal_thinking(ep))
    timeout = max(10, int(s.get("memory_review_timeout") or 120))
    specs = [{"name": t.name, "description": t.description, "parameters": t.parameters}
             for n, t in tools.REGISTRY.items() if n in MEMORY_TOOLS]
    existing = memories.list_memories()
    mem_txt = "\n".join("- " + memories.line(m) for m in existing) or "(none yet)"
    if s.get("memory_review_context") == "full":
        # Continue the real conversation untouched (same system prompt and history, so the server's prompt cache is reused;
        # compaction summaries are applied exactly as in the chat) and only append the review task as a new user turn.
        from . import agent
        msgs = await agent.prepare(store.get_messages(conv_id), ep, conv_id)
        msgs.append({"role": "user", "parts": [{"type": "text", "text": f"{FULL_TASK}\n\nCurrent memories:\n{mem_txt}"}]})
    else:
        msgs = [
            {"role": "system", "text": SYSTEM},
            {"role": "user", "parts": [{"type": "text", "text": f"Existing memories:\n{mem_txt}\n\nChat transcript:\n{text}"}]},
        ]
    log: list[str] = []
    steps: list[dict[str, Any]] = []
    t0 = time.time()
    body: dict[str, Any] = {"status": "running", "model": ep.get("model", ""), "memories_seen": len(existing), "steps": steps, "actions": log}
    mid = store.add_message(conv_id, "review", body)

    async def loop() -> None:
        for _ in range(6):
            calls: list[dict[str, Any]] = []
            out = ""
            async for ev in stream_completion(ep, msgs, specs, ep.get("max_output_tokens") or None):
                if ev["type"] == "tool_call":
                    calls.append({"id": ev["id"], "name": ev["name"], "args": ev["args"]})
                elif ev["type"] == "text":
                    out += ev["delta"]
            msgs.append({"role": "assistant", "text": out, "tool_calls": calls})
            step = {"text": out.strip(), "calls": []}
            steps.append(step)
            store.update_message(mid, {**body, "seconds": round(time.time() - t0, 1)})
            if not calls:
                return
            ctx = tools.ToolContext(conv_id, ep, _noop)
            for c in calls:
                t = tools.REGISTRY.get(c["name"]) if c["name"] in MEMORY_TOOLS else None
                if not t or "_raw" in c["args"]:
                    res = tools.err("Only valid memory tool calls are allowed.")
                else:
                    try:
                        res = await t.handler(ctx, c["args"])
                        if not res.is_error:
                            log.append(f"{c['name']}: {c['args']}")
                    except Exception as e:
                        res = tools.err(str(e))
                msgs.append({"role": "tool", "id": c["id"], "name": c["name"], "text": res.text, "parts": []})
                step["calls"].append({"name": c["name"], "args": c["args"], "result": res.text, "is_error": res.is_error})
                store.update_message(mid, {**body, "seconds": round(time.time() - t0, 1)})

    try:
        await asyncio.wait_for(loop(), timeout)
        body["status"] = "done"
    except asyncio.TimeoutError:
        body["status"] = "timeout"
    except Exception as e:  # LLM errors: give up quietly but show why
        body["status"] = "error"
        body["error"] = str(e)[:400]
    body["seconds"] = round(time.time() - t0, 1)
    store.update_message(mid, body)
    return log


async def _noop(_p: dict[str, Any]) -> None:
    return None
