"""Streaming clients for OpenAI Chat Completions, OpenAI Responses and Anthropic Messages.

All three adapters consume the same neutral message list and yield the same events:
    {"type": "text", "delta": str}
    {"type": "reasoning", "delta": str}
    {"type": "tool_call", "id": str, "name": str, "args": dict}
    {"type": "usage", "input": int, "output": int, "cached"?: int, "reasoning"?: int, "server_tps"?: float}
Neutral messages:
    {"role": "system", "text": str}
    {"role": "user", "parts": [{"type":"text","text"} | {"type":"image","mime","b64"} | {"type":"video","mime","b64"}]}
    {"role": "assistant", "text": str, "tool_calls": [{"id","name","args"}]}
    {"role": "tool", "id": str, "name": str, "text": str, "parts": [media parts]}
"""
from __future__ import annotations

import asyncio
import time

import json
import re
from collections.abc import AsyncIterator
from typing import Any

import aiohttp

TIMEOUT = aiohttp.ClientTimeout(total=None, connect=30, sock_read=900)


class LLMError(Exception):
    pass


def _request(ep: dict[str, Any], path: str) -> tuple[str, dict[str, str]]:
    """(url, headers) for an API path such as 'chat/completions', with the format's authentication."""
    h = {"Content-Type": "application/json", **(ep.get("extra_headers") or {})}
    base = ep["base_url"]
    if ep["api_format"] == "anthropic":
        h["anthropic-version"] = "2023-06-01"
        if ep.get("api_key"):
            h["x-api-key"] = ep["api_key"]
        return (f"{base}/{path}" if base.endswith("/v1") else f"{base}/v1/{path}"), h
    if ep.get("api_key"):
        h["Authorization"] = f"Bearer {ep['api_key']}"
    return f"{base}/{path}", h


def _session() -> aiohttp.ClientSession:
    # Some APIs put a whole response (instructions, tools, output) on one SSE line: allow long lines.
    return aiohttp.ClientSession(timeout=TIMEOUT, read_bufsize=2 ** 23)


async def _sse(resp: aiohttp.ClientResponse) -> AsyncIterator[tuple[str | None, str]]:
    event: str | None = None
    try:
        async for raw in resp.content:
            line = raw.decode("utf-8", "replace").rstrip("\r\n")
            if not line:
                event = None
                continue
            if line.startswith(":"):
                continue
            if line.startswith("event:"):
                event = line[6:].strip()
            elif line.startswith("data:"):
                yield event, line[5:].strip()
    except (aiohttp.ClientError, ValueError) as e:   # dropped connection, oversized line
        raise LLMError(f"The model connection broke mid-response: {type(e).__name__}: {e}") from e

def _loads(s: str) -> dict[str, Any]:
    if not s:
        return {}
    try:
        v = json.loads(s)
        return v if isinstance(v, dict) else {"value": v}
    except Exception:
        return {"_raw": s}


async def _check(resp: aiohttp.ClientResponse) -> None:
    if resp.status >= 400:
        body = (await resp.text())[:1500]
        raise LLMError(f"HTTP {resp.status} from model endpoint: {body}")


def _data_url(p: dict[str, Any]) -> str:
    return f"data:{p['mime']};base64,{p['b64']}"


# ============================================================ OpenAI Chat Completions
def _chat_parts(parts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    conv = {"text": lambda p: {"type": "text", "text": p["text"]},
            "image": lambda p: {"type": "image_url", "image_url": {"url": _data_url(p)}},
            "video": lambda p: {"type": "video_url", "video_url": {"url": _data_url(p)}}}
    return [conv[p["type"]](p) for p in parts if p["type"] in conv]


def _chat_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    media: list[dict[str, Any]] = []   # media returned by the current group of tool results

    def flush() -> None:
        # Tool messages can't carry media in this API, and the tool results of one assistant turn must stay together:
        # the media follows the whole group as one user message.
        if media:
            out.append({"role": "user", "content": list(media)})
            media.clear()

    for m in messages:
        r = m["role"]
        if r == "system":
            out.append({"role": "system", "content": m["text"]})
        elif r == "user":
            flush()
            parts = _chat_parts(m["parts"])
            out.append({"role": "user", "content": parts if len(parts) != 1 or parts[0]["type"] != "text" else parts[0]["text"]})
        elif r == "assistant":
            flush()
            msg: dict[str, Any] = {"role": "assistant", "content": m.get("text") or None}
            if m.get("tool_calls"):
                msg["tool_calls"] = [
                    {"id": c["id"], "type": "function",
                     "function": {"name": c["name"], "arguments": json.dumps(c["args"], ensure_ascii=False)}}
                    for c in m["tool_calls"]
                ]
            out.append(msg)
        elif r == "tool":
            out.append({"role": "tool", "tool_call_id": m["id"], "content": m["text"] or "(no output)"})
            if m.get("parts"):
                media.append({"type": "text", "text": f"[Media returned by tool call {m['name']}]"})
                media.extend(_chat_parts(m["parts"]))
    flush()
    return out


async def _stream_chat(ep, messages, tools, max_tokens) -> AsyncIterator[dict[str, Any]]:
    body: dict[str, Any] = {
        "model": ep["model"],
        "messages": _chat_messages(messages),
        "stream": True,
        "stream_options": {"include_usage": True},
        **({"max_tokens": max_tokens} if max_tokens else {}),
    }
    if tools:
        body["tools"] = [{"type": "function", "function": t} for t in tools]
    if _effort(ep):
        body["reasoning_effort"] = _effort(ep)
    url, headers = _request(ep, "chat/completions")
    calls: list[dict[str, Any]] = []
    by_id: dict[str, dict[str, Any]] = {}
    by_index: dict[int, dict[str, Any]] = {}
    usage_obj: dict[str, Any] = {}
    timings: dict[str, Any] = {}
    async with _session() as s:
        async with s.post(url, json=body, headers=headers) as resp:
            await _check(resp)
            async for _, data in _sse(resp):
                if data == "[DONE]":
                    break
                j = _loads(data)
                if j.get("error"):
                    raise LLMError(str(j["error"]))
                if j.get("usage"):
                    usage_obj = j["usage"]
                if j.get("timings"):
                    timings = j["timings"]
                for ch in j.get("choices") or []:
                    d = ch.get("delta") or {}
                    rc = d.get("reasoning_content") or d.get("reasoning")
                    if rc:
                        yield {"type": "reasoning", "delta": rc}
                    if d.get("content"):
                        yield {"type": "text", "delta": d["content"]}
                    for tc in d.get("tool_calls") or []:
                        raw_idx = tc.get("index")
                        idx = raw_idx if isinstance(raw_idx, int) and not isinstance(raw_idx, bool) else None
                        tid = tc.get("id") or ""
                        if tid and tid in by_id:
                            c = by_id[tid]
                        elif tid:
                            if idx is not None and idx in by_index and not by_index[idx]["id"]:
                                c = by_index[idx]
                                c["id"] = tid
                            else:
                                c = {"id": tid, "name": "", "args": "", "index": idx if idx is not None else len(calls), "seq": len(calls)}
                                calls.append(c)
                            by_id[tid] = c
                            if idx is not None:
                                by_index[idx] = c
                        elif idx is not None and idx in by_index:
                            c = by_index[idx]
                        elif idx is None and calls:
                            c = calls[-1]
                        else:
                            c = {"id": "", "name": "", "args": "", "index": idx if idx is not None else len(calls), "seq": len(calls)}
                            calls.append(c)
                            if idx is not None:
                                by_index[idx] = c
                        f = tc.get("function") or {}
                        if f.get("name"):
                            c["name"] += f["name"]
                        if f.get("arguments"):
                            c["args"] += f["arguments"]
    for i, c in enumerate(sorted(calls, key=lambda x: (x["index"], x["seq"]))):
        yield {"type": "tool_call", "id": c["id"] or f"call_{i}", "name": c["name"], "args": _loads(c["args"])}
    if usage_obj or timings:
        u = usage_obj
        yield _usage_event(u.get("prompt_tokens"), u.get("completion_tokens"),
                           (u.get("prompt_tokens_details") or {}).get("cached_tokens") or u.get("cache_read_input_tokens"),
                           (u.get("completion_tokens_details") or {}).get("reasoning_tokens"), timings)


# ============================================================ OpenAI Responses
def _resp_parts(parts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    conv = {"text": lambda p: {"type": "input_text", "text": p["text"]},
            "image": lambda p: {"type": "input_image", "image_url": _data_url(p)},
            "video": lambda p: {"type": "input_video", "video_url": _data_url(p)}}
    return [conv[p["type"]](p) for p in parts if p["type"] in conv]


def _responses_input(messages: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    system = ""
    items: list[dict[str, Any]] = []
    for m in messages:
        r = m["role"]
        if r == "system":
            system += m["text"] + "\n"
        elif r == "user":
            items.append({"role": "user", "content": _resp_parts(m["parts"])})
        elif r == "assistant":
            if m.get("text"):
                items.append({"role": "assistant", "content": [{"type": "output_text", "text": m["text"]}]})
            for c in m.get("tool_calls") or []:
                items.append({"type": "function_call", "call_id": c["id"], "name": c["name"],
                              "arguments": json.dumps(c["args"], ensure_ascii=False)})
        elif r == "tool":
            items.append({"type": "function_call_output", "call_id": m["id"], "output": m["text"] or "(no output)"})
            if m.get("parts"):
                items.append({"role": "user", "content": [{"type": "input_text", "text": f"[Media returned by tool call {m['name']}]"},
                                                          *_resp_parts(m["parts"])]})
    return system.strip(), items


async def _stream_responses(ep, messages, tools, max_tokens) -> AsyncIterator[dict[str, Any]]:
    system, items = _responses_input(messages)
    body: dict[str, Any] = {
        "model": ep["model"], "input": items, "stream": True, "store": False,
        **({"max_output_tokens": max_tokens} if max_tokens else {}),
    }
    if system:
        body["instructions"] = system
    if tools:
        body["tools"] = [{"type": "function", **t} for t in tools]
    if _effort(ep):
        body["reasoning"] = {"effort": _effort(ep), "summary": "auto"}
    url, headers = _request(ep, "responses")
    async with _session() as s:
        async with s.post(url, json=body, headers=headers) as resp:
            await _check(resp)
            async for event, data in _sse(resp):
                if data == "[DONE]":
                    break
                j = _loads(data)
                t = j.get("type") or event
                if t == "response.output_text.delta":
                    yield {"type": "text", "delta": j.get("delta", "")}
                elif t in ("response.reasoning_summary_text.delta", "response.reasoning_text.delta"):
                    yield {"type": "reasoning", "delta": j.get("delta", "")}
                elif t == "response.output_item.done":
                    it = j.get("item") or {}
                    if it.get("type") == "function_call":
                        yield {"type": "tool_call", "id": it.get("call_id") or it.get("id"),
                               "name": it.get("name", ""), "args": _loads(it.get("arguments", ""))}
                elif t == "response.completed":
                    u = (j.get("response") or {}).get("usage") or {}
                    yield _usage_event(u.get("input_tokens"), u.get("output_tokens"),
                                       (u.get("input_tokens_details") or {}).get("cached_tokens"),
                                       (u.get("output_tokens_details") or {}).get("reasoning_tokens"))
                elif t in ("response.failed", "error"):
                    raise LLMError(json.dumps(j.get("response", {}).get("error") or j)[:800])


# ============================================================ Anthropic Messages
def _anthropic_messages(messages: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    def blocks(parts):
        out = []
        for p in parts:
            if p["type"] == "text":
                out.append({"type": "text", "text": p["text"]})
            elif p["type"] == "image":
                out.append({"type": "image", "source": {"type": "base64", "media_type": p["mime"], "data": p["b64"]}})
            # Anthropic has no native video block; callers fall back to frames for this format.
        return out

    system = ""
    out: list[dict[str, Any]] = []

    def push(role: str, content: list[dict[str, Any]]):
        if out and out[-1]["role"] == role:
            out[-1]["content"].extend(content)  # consecutive same-role turns must merge
        else:
            out.append({"role": role, "content": content})

    for m in messages:
        r = m["role"]
        if r == "system":
            system += m["text"] + "\n"
        elif r == "user":
            push("user", blocks(m["parts"]))
        elif r == "assistant":
            c: list[dict[str, Any]] = list(m.get("thinking") or [])   # signed thinking blocks must lead the turn they belong to
            if m.get("text"):
                c.append({"type": "text", "text": m["text"]})
            for tc in m.get("tool_calls") or []:
                c.append({"type": "tool_use", "id": tc["id"], "name": tc["name"], "input": tc["args"]})
            if c:
                push("assistant", c)
        elif r == "tool":
            content = [{"type": "text", "text": m["text"] or "(no output)"}] + blocks(m.get("parts") or [])
            push("user", [{"type": "tool_result", "tool_use_id": m["id"], "content": content}])
    return system.strip(), out


async def _stream_anthropic(ep, messages, tools, max_tokens) -> AsyncIterator[dict[str, Any]]:
    max_tokens = max_tokens or 16000  # Anthropic requires an explicit limit
    system, msgs = _anthropic_messages(messages)
    body: dict[str, Any] = {"model": ep["model"], "messages": msgs, "max_tokens": max_tokens, "stream": True}
    if system:
        body["system"] = system
    if tools:
        body["tools"] = [
            {"name": t["name"], "description": t["description"], "input_schema": t["parameters"]} for t in tools
        ]
    budgets = {"low": 2048, "medium": 8000, "high": 16000, "xhigh": 32000, "max": 32000}
    eff = (ep.get("reasoning_effort") or "").lower()
    # Mid tool loop the API demands the thinking block of the pending tool_use turn; without one (older chats, a turn made by
    # another model) thinking has to stay off for this request.
    pending = next((m for m in reversed(messages) if m["role"] != "tool"), None)
    resumable = not (pending and pending["role"] == "assistant" and pending.get("tool_calls") and not pending.get("thinking"))
    if eff in budgets and max_tokens > budgets[eff] + 1024 and resumable:
        body["thinking"] = {"type": "enabled", "budget_tokens": budgets[eff]}
    url, headers = _request(ep, "messages")
    blocks: dict[int, dict[str, Any]] = {}
    thinking: list[dict[str, Any]] = []
    usage_in = cache_read = 0
    async with _session() as s:
        async with s.post(url, json=body, headers=headers) as resp:
            await _check(resp)
            async for event, data in _sse(resp):
                j = _loads(data)
                t = j.get("type") or event
                if t == "message_start":
                    mu = (j.get("message") or {}).get("usage") or {}
                    cache_read = mu.get("cache_read_input_tokens", 0) or 0
                    usage_in = (mu.get("input_tokens", 0) or 0) + cache_read + (mu.get("cache_creation_input_tokens", 0) or 0)
                elif t == "content_block_start":
                    cb = j.get("content_block") or {}
                    blocks[j["index"]] = {"type": cb.get("type"), "id": cb.get("id"), "name": cb.get("name"), "json": "",
                                          "thinking": cb.get("thinking") or "", "signature": cb.get("signature") or "", "data": cb.get("data")}
                elif t == "content_block_delta":
                    d = j.get("delta") or {}
                    if d.get("type") == "text_delta":
                        yield {"type": "text", "delta": d.get("text", "")}
                    elif d.get("type") == "thinking_delta":
                        blocks[j["index"]]["thinking"] += d.get("thinking", "")
                        yield {"type": "reasoning", "delta": d.get("thinking", "")}
                    elif d.get("type") == "signature_delta":
                        blocks[j["index"]]["signature"] += d.get("signature", "")
                    elif d.get("type") == "input_json_delta":
                        blocks[j["index"]]["json"] += d.get("partial_json", "")
                elif t == "content_block_stop":
                    b = blocks.pop(j["index"], None)
                    if b and b["type"] == "tool_use":
                        yield {"type": "tool_call", "id": b["id"], "name": b["name"], "args": _loads(b["json"])}
                    elif b and b["type"] == "thinking" and b["signature"]:
                        thinking.append({"type": "thinking", "thinking": b["thinking"], "signature": b["signature"]})
                    elif b and b["type"] == "redacted_thinking" and b["data"]:
                        thinking.append({"type": "redacted_thinking", "data": b["data"]})
                elif t == "message_delta":
                    if thinking:
                        yield {"type": "thinking_blocks", "blocks": thinking, "endpoint": ep.get("id")}
                    yield _usage_event(usage_in, (j.get("usage") or {}).get("output_tokens"), cache_read)
                elif t == "error":
                    raise LLMError(json.dumps(j.get("error") or j)[:800])


# ============================================================ public API
def _effort(ep: dict[str, Any]) -> str:
    """The reasoning effort to send. 'off' is our old spelling of the standard 'none'."""
    e = str(ep.get("reasoning_effort") or "").strip().lower()
    return "none" if e == "off" else e


def minimal_thinking(ep: dict[str, Any]) -> dict[str, Any]:
    """The endpoint with thinking turned down for quick background jobs (titles, memory review).
    Models that reject the 'none' effort are retried with no effort setting at all."""
    return {**ep, "reasoning_effort": "none" if ep.get("reasoning_effort") else "", "effort_optional": True}


async def _wrap_stream(ep: dict[str, Any], messages: list[dict[str, Any]], tools: list[dict[str, Any]], max_tokens: int) -> AsyncIterator[dict[str, Any]]:
    try:
        async for ev in _stream(ep, messages, tools, max_tokens):
            yield ev
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as e:
        msg = str(e) or type(e).__name__
        raise LLMError(f"Could not reach the model endpoint: {type(e).__name__}: {msg}") from e


async def stream_completion(ep: dict[str, Any], messages: list[dict[str, Any]], tools: list[dict[str, Any]], max_tokens: int) -> AsyncIterator[dict[str, Any]]:
    started = False
    try:
        async for ev in _wrap_stream(ep, messages, tools, max_tokens):
            started = True
            yield ev
        return
    except LLMError as e:
        if started or not (ep.get("effort_optional") and _effort(ep) and "HTTP 4" in str(e) and re.search(r"reasoning|effort|thinking", str(e), re.I)):
            raise
    async for ev in _wrap_stream({**ep, "reasoning_effort": ""}, messages, tools, max_tokens):
        yield ev


def _stream(ep: dict[str, Any], messages: list[dict[str, Any]], tools: list[dict[str, Any]], max_tokens: int):
    fmt = ep["api_format"]
    if fmt == "openai_chat":
        return _stream_chat(ep, messages, tools, max_tokens)
    if fmt == "openai_responses":
        return _stream_responses(ep, messages, tools, max_tokens)
    if fmt == "anthropic":
        return _stream_anthropic(ep, messages, tools, max_tokens)
    raise LLMError(f"unknown api_format {fmt}")


def _usage_event(inp: Any, out: Any, cached: Any = 0, reasoning: Any = 0, timings: dict[str, Any] | None = None) -> dict[str, Any]:
    """Normalised usage event. Optional fields are only present when the server reported them."""
    ev: dict[str, Any] = {"type": "usage", "input": int(inp or 0), "output": int(out or 0)}
    if cached:
        ev["cached"] = int(cached)
    if reasoning:
        ev["reasoning"] = int(reasoning)
    t = timings or {}   # llama.cpp-style per-request timings
    if t.get("predicted_per_second"):
        ev["server_tps"] = float(t["predicted_per_second"])
    if t.get("prompt_per_second"):
        ev["server_prompt_tps"] = float(t["prompt_per_second"])
    return ev


def _first_int(m: dict[str, Any], keys: tuple[str, ...]) -> int | None:
    for src in (m, m.get("top_provider") or {}):
        for k in keys:
            v = src.get(k)
            if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0:
                return int(v)
    return None


async def list_models(ep: dict[str, Any]) -> list[dict[str, Any]]:
    """Best-effort /models lookup, used by the settings UI to fill the model picker."""
    url, headers = _request(ep, "models")
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as s:
            async with s.get(url, headers=headers) as resp:
                await _check(resp)
                j = await resp.json(content_type=None)
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as e:
        msg = str(e) or type(e).__name__
        raise LLMError(f"Could not reach the model endpoint: {type(e).__name__}: {msg}") from e
    out = []
    for m in j.get("data", []):
        arch = m.get("architecture") or {}
        mods = arch.get("input_modalities") or []
        out.append({
            "id": m.get("id"),
            "video": "video" in mods,
            "images": ("image" in mods) if mods else None,
            "efforts": m.get("reasoning_efforts") or [],
            "context": _first_int(m, ("max_model_len", "context_length", "context_window", "max_context_length", "max_input_tokens", "input_token_limit")),
            "max_output": _first_int(m, ("max_output_tokens", "max_completion_tokens", "max_tokens", "output_token_limit")),
        })
    return out


_limits_cache: dict[tuple[str, str], tuple[float, dict[str, Any]]] = {}


async def with_limits(ep: dict[str, Any]) -> dict[str, Any]:
    """Fill an unset context window / max output from the model API (/models); context falls back to 128k, max output stays unset."""
    from .config import DEFAULT_CONTEXT

    if ep.get("context_window") and ep.get("max_output_tokens"):
        return ep
    key = (ep.get("base_url", ""), ep.get("model", ""))
    now = time.time()
    hit = _limits_cache.get(key)
    if not hit or now - hit[0] > (3600 if hit[1] else 300):
        info: dict[str, Any] = {}
        try:
            for m in await list_models(ep):
                if m.get("id") == ep.get("model"):
                    info = {"context": m.get("context"), "max_output": m.get("max_output")}
                    break
        except Exception:
            pass
        hit = _limits_cache[key] = (now, info)
    info = hit[1]
    return {**ep, "context_window": ep.get("context_window") or info.get("context") or DEFAULT_CONTEXT,
            "max_output_tokens": ep.get("max_output_tokens") or info.get("max_output") or None}
