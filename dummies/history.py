"""Read access to past conversations for the assistant: list, fuzzy-search and page through chat histories.

Messages are numbered per conversation, starting at 1, counting only the user, assistant and tool messages
(what a person would call the transcript; review notes, memory/tool update notes and errors are skipped).
"""
from __future__ import annotations

import difflib
import json
import re
from typing import Any

from . import memories, store

ROLES = ("user", "assistant", "tool")
_WORD = re.compile(r"\w+", re.UNICODE)


def transcript(cid: str) -> list[dict[str, Any]]:
    """The conversation's visible messages with a 1-based `num`."""
    out = []
    for m in store.get_messages(cid):
        if m["role"] in ROLES:
            out.append({**m, "num": len(out) + 1})
    return out


def message_text(m: dict[str, Any]) -> str:
    """Plain searchable text of one message."""
    r = m["role"]
    t = (m.get("text") or "").strip()
    if r == "user":
        names = ", ".join(a.get("name", "") for a in m.get("attachments") or [])
        return t + (f"\n[attachments: {names}]" if names else "")
    if r == "assistant":
        calls = ""
        if m.get("tool_calls"):
            calls = "\n" + "\n".join(f"[tool call] {c['name']}({json.dumps(c.get('args'), ensure_ascii=False)})" for c in m["tool_calls"])
        return t + calls
    return f"[{m.get('name') or 'tool'}{' error' if m.get('is_error') else ''}] {t}"


def resolve_id(conversation_id: str) -> str | None:
    """Exact id, or a unique prefix of one."""
    cid = (conversation_id or "").strip().lstrip("#")
    if not cid:
        return None
    if store.get_conversation(cid):
        return cid
    hits = [c["id"] for c in store.list_conversations() if c["id"].startswith(cid)]
    return hits[0] if len(hits) == 1 else None


def list_recent(limit: int) -> list[dict[str, Any]]:
    return [{**c, "messages": store.count_messages(c["id"], ROLES)} for c in store.list_conversations()[: max(1, limit)]]


def _matches(text: str, query: str, words: list[str]) -> tuple[float, list[int]]:
    """(score 0-1, start offsets of matching spots). Exact phrase first, then per-word fuzzy matching."""
    low = text.lower()
    q = query.lower().strip()
    if q and q in low:
        spots, i = [], low.find(q)
        while i != -1 and len(spots) < 5:
            spots.append(i)
            i = low.find(q, i + len(q))
        return 1.0, spots
    if not words:
        return 0.0, []
    found: dict[str, list[int]] = {}
    toks = [(mm.group(0), mm.start()) for mm in _WORD.finditer(low)]
    vocab = {t for t, _ in toks}
    for w in words:
        if w in vocab:
            ok = {w}
        else:
            ok = set(difflib.get_close_matches(w, vocab, n=3, cutoff=0.8)) if len(w) > 3 else set()
        if ok:
            found[w] = [p for t, p in toks if t in ok]
    if not found:
        return 0.0, []
    frac = len(found) / len(words)
    if len(words) > 1 and frac < 0.6:
        return 0.0, []
    # anchor on the spot where the most distinct query words sit closest together
    allpos = sorted((p, w) for w, ps in found.items() for p in ps)
    best, best_p = 0, allpos[0][0]
    for i, (p, _) in enumerate(allpos):
        n = len({w for pp, w in allpos[i:] if pp - p <= 300})
        if n > best:
            best, best_p = n, p
    return 0.9 * frac, [best_p]


def _without_pending_calls(msgs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drop tool calls that have no result yet: in the chat that is searching, that is the search call itself, which would
    otherwise always be the best match for its own query."""
    done = {m.get("tool_call_id") for m in msgs if m["role"] == "tool"}
    return [{**m, "tool_calls": [c for c in m["tool_calls"] if c.get("id") in done]} if m["role"] == "assistant" and m.get("tool_calls") else m
            for m in msgs]


def search(query: str, conversation_id: str | None, before: int, after: int, max_results: int, current: str | None = None) -> list[dict[str, Any]]:
    words = _WORD.findall(query.lower())
    convs = [store.get_conversation(conversation_id)] if conversation_id else store.list_conversations()
    hits: list[dict[str, Any]] = []
    for order, c in enumerate(convs):
        if not c:
            continue
        msgs = transcript(c["id"])
        for m in _without_pending_calls(msgs) if c["id"] == current else msgs:
            text = message_text(m)
            score, spots = _matches(text, query, words)
            for pos in spots[:3]:
                lo, hi = max(0, pos - before), min(len(text), pos + len(query) + after)
                hits.append({"score": score, "order": order, "conv": c, "num": m["num"], "role": m["role"], "created": m.get("created"),
                             "snippet": ("…" if lo else "") + text[lo:hi] + ("…" if hi < len(text) else "")})
    hits.sort(key=lambda h: (-h["score"], h["order"], h["num"]))
    return hits[:max_results]


def fmt_message(m: dict[str, Any], limit: int) -> str:
    t = message_text(m)
    cut = f"\n… [{len(t) - limit} more chars; narrow the range or search for the part you need]" if len(t) > limit else ""
    return f"#{m['num']} {m['role']} ({memories.fmt_time(m.get('created'))}):\n{t[:limit]}{cut}"
