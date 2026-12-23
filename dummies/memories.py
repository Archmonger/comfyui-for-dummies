"""Tiny persistent memory store the assistant can read/write (lessons learned, user preferences)."""
from __future__ import annotations

import json
import threading
import time
import uuid
from typing import Any

from .config import data_dir

_lock = threading.Lock()
MAX_LEN = 600


def _path():
    return data_dir() / "memories.json"


def _load() -> list[dict[str, Any]]:
    try:
        return json.loads(_path().read_text("utf-8"))
    except Exception:
        return []


def _save(items: list[dict[str, Any]]) -> None:
    tmp = _path().with_suffix(".tmp")
    tmp.write_text(json.dumps(items, indent=2, ensure_ascii=False), "utf-8")
    tmp.replace(_path())


def check(text: str) -> str:
    text = (text or "").strip()
    if len(text) > MAX_LEN:
        raise ValueError(f"Memory is too long ({len(text)} characters; the limit is {MAX_LEN}). Shorten it, or split it into several memories.")
    return text


def fmt_time(ts: float | None) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts)) if ts else "unknown"


def line(m: dict[str, Any]) -> str:
    """One memory as shown to a model: id, added/modified dates, full (never truncated) text."""
    created = m.get("created")
    return f"[{m['id']}] (added {fmt_time(created)}, modified {fmt_time(m.get('modified') or created)}) {m['text']}"


def snapshot() -> dict[str, dict[str, Any]]:
    return {m["id"]: {"text": m["text"], "created": m.get("created"), "modified": m.get("modified") or m.get("created")}
            for m in list_memories()}


def diff(old: dict[str, dict[str, Any]], new: dict[str, dict[str, Any]]) -> dict[str, list[Any]]:
    return {
        "added": [{"id": i, **v} for i, v in new.items() if i not in old],
        "updated": [{"id": i, **v, "old_text": old[i]["text"]} for i, v in new.items() if i in old and old[i]["text"] != v["text"]],
        "removed": [{"id": i, **v} for i, v in old.items() if i not in new],
    }


def list_memories() -> list[dict[str, Any]]:
    with _lock:
        return _load()


def search(query: str, limit: int = 10) -> list[tuple[float, dict[str, Any]]]:
    """Approximate (fuzzy) search: best of substring hit, token overlap and difflib similarity per memory."""
    import difflib
    import re
    q = query.lower().strip()
    qt = set(re.findall(r"\w+", q))
    out: list[tuple[float, dict[str, Any]]] = []
    for m in list_memories():
        t = m["text"].lower()
        tt = set(re.findall(r"\w+", t))
        score = 1.0 if q and q in t else 0.0
        if qt:
            # token overlap, with fuzzy per-token matching so typos/stems still count
            hit = sum(1 for w in qt if w in tt or difflib.get_close_matches(w, tt, n=1, cutoff=0.8))
            score = max(score, 0.9 * hit / len(qt))
        score = max(score, difflib.SequenceMatcher(None, q, t).ratio())
        if score >= 0.3:
            out.append((score, m))
    out.sort(key=lambda x: -x[0])
    return out[: max(1, limit)]


def _norm(mid: str) -> str:
    """Ids are shown as [a1b2c3]; accept them with or without the brackets."""
    return (mid or "").strip().strip("[]")


def get(mid: str) -> dict[str, Any] | None:
    for m in list_memories():
        if m["id"] == _norm(mid):
            return m
    return None


def add(text: str) -> dict[str, Any]:
    text = check(text)
    with _lock:
        items = _load()
        now = time.time()
        m = {"id": uuid.uuid4().hex[:6], "text": text, "created": now, "modified": now}
        items.append(m)
        _save(items)
    return m


def edit(mid: str, text: str) -> bool:
    with _lock:
        items = _load()
        for m in items:
            if m["id"] == _norm(mid):
                if not check(text):
                    raise ValueError("A memory can't be empty. Remove it instead.")
                m["text"] = check(text)
                m["modified"] = time.time()
                _save(items)
                return True
    return False


def remove(mid: str) -> bool:
    with _lock:
        items = _load()
        new = [m for m in items if m["id"] != _norm(mid)]
        if len(new) == len(items):
            return False
        _save(new)
    return True


def prompt_block() -> str:
    from .config import load_settings
    if not load_settings().get("memories_enabled", True):
        return ""
    items = list_memories()
    if not items:
        return ""
    return ("\n\nYour memories (saved by you or the user across chats; use add_memory/edit_memory/remove_memory to maintain them):\n"
            + "\n".join("- " + line(m) for m in items))
