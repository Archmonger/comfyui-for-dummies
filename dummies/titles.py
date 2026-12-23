"""LLM-generated chat titles and recommended prompts."""
from __future__ import annotations

import json
import re
import time
from typing import Any

from . import config, store
from .llm import minimal_thinking, stream_completion


async def _complete(ep: dict[str, Any], system: str, user: str, max_tokens: int = 400) -> str:
    ep = minimal_thinking(ep)
    text = ""
    msgs = [{"role": "system", "text": system}, {"role": "user", "parts": [{"type": "text", "text": user}]}]
    async for ev in stream_completion(ep, msgs, [], max_tokens):
        if ev["type"] == "text":
            text += ev["delta"]
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S | re.I)
    text = re.sub(r"<think>.*$", "", text, flags=re.S | re.I)
    if "</think>" in text.lower():
        text = re.split(r"</think>", text, flags=re.I)[-1]
    return text.strip()


def _user_texts(cid: str) -> list[str]:
    return [m["text"].strip() for m in store.get_messages(cid) if m["role"] == "user" and (m.get("text") or "").strip()]


def _recent_titles(exclude: str | None, n: int) -> list[str]:
    return [c["title"] for c in store.list_conversations() if c["id"] != exclude and c["title"] != "New chat"][:n]


def _clip(s: str, n: int = 600) -> str:
    return s if len(s) <= n else s[:n] + "…"


async def generate_title(cid: str, ep: dict[str, Any]) -> str | None:
    s = config.load_settings()
    n = int(s.get("history_context", 20))
    texts = _user_texts(cid)
    if not texts:
        return None
    prior = _recent_titles(cid, n)
    user = ("Existing chat titles (keep a consistent style with these):\n" + ("\n".join(f"- {t}" for t in prior) or "(none)")
            + "\n\nThe user's messages in this chat, in order:\n" + "\n".join(f"{i + 1}. {_clip(t)}" for i, t in enumerate(texts[:12]))
            + "\n\nWrite the title for this chat.")
    out = await _complete(ep, "You write short chat titles (2-6 words, no quotes, no trailing punctuation, same language as the user). "
                              "Reply with ONLY the title.", user, 60)
    title = out.splitlines()[0].strip().strip("\"'`*# ").rstrip(".") if out else ""
    return title[:80] or None


async def auto_title(cid: str, ep: dict[str, Any]) -> None:
    try:
        t = await generate_title(cid, ep)
        if t:
            store.rename_conversation(cid, t)
    except Exception:
        pass  # keep the provisional title


# ---------------------------------------------------------------- suggestions
def _path():
    return config.data_dir() / "suggestions.json"


def cached_suggestions() -> list[dict[str, str]]:
    try:
        return json.loads(_path().read_text("utf-8")).get("items", [])
    except Exception:
        return []


def first_messages(n: int) -> list[str]:
    out = []
    for c in store.list_conversations():
        t = _user_texts(c["id"])
        if t:
            out.append(t[0])
        if len(out) >= n:
            break
    return out


async def refresh_suggestions(ep: dict[str, Any]) -> list[dict[str, str]]:
    s = config.load_settings()
    n = int(s.get("history_context", 20))
    count = max(1, min(6, int(s.get("suggestion_count", 5))))
    firsts = first_messages(n)
    if not firsts:
        return []
    user = ("The user's most recent opening prompts to an image/video generation assistant:\n" + "\n".join(f"- {_clip(t, 300)}" for t in firsts)
            + f"\n\nSuggest {count} new prompts they might enjoy next, matching their interests but not repeating them. "
              'Reply with ONLY a JSON array of objects {"label": "<3-6 words>", "prompt": "<full prompt>"}.')
    out = await _complete(ep, "You suggest creative prompts for an AI image/video generation assistant.", user, 700)
    m = re.search(r"\[.*\]", out, re.S)
    try:
        items = [{"label": str(i["label"])[:60], "prompt": str(i["prompt"])[:400]} for i in json.loads(m.group(0)) if i.get("label") and i.get("prompt")] if m else []
    except Exception:
        items = []
    items = items[:count]
    if items:
        _path().write_text(json.dumps({"items": items, "updated": time.time()}, ensure_ascii=False), "utf-8")
    return items


async def auto_suggestions(ep: dict[str, Any]) -> None:
    try:
        await refresh_suggestions(ep)
    except Exception:
        pass
