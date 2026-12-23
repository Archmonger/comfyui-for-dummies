"""Settings and paths for ComfyUI For Dummies."""
from __future__ import annotations

import json
import os
import threading
import uuid
from pathlib import Path
from typing import Any

API_FORMATS = ("openai_chat", "openai_responses", "anthropic")
SECRET_MASK = "********"

DEFAULT_SETTINGS: dict[str, Any] = {
    "endpoints": [],
    "active_endpoint": None,
    "default_endpoint": None,   # model preselected for new chats (None = keep the last one used)
    "compact_threshold": 80,
    "compact_keep": 15,
    "embed_in_tools": True,
    "allow_hf_downloads": True,
    "allow_url_downloads": True,
    "allow_delete_workflows": False,
    "allow_delete_models": False,
    "allow_web_search": True,
    "memories_enabled": True,
    "auto_review_memories": True,
    "memory_reviewer_endpoint": "",
    "memory_review_timeout": 120,
    "memory_review_idle": 60,
    "memory_review_context": "snippet",
    "hf_token": "",
    "extra_instructions": "",
    "auto_title": True,
    "auto_suggestions": True,
    "history_context": 20,
    "suggestion_count": 5,
    "gallery_page_size": 25,
    "send_on_enter": True,
    "expand_tool_calls": False,
    "expand_reasoning": False,
    "wide_chat": False,
    "notify_done": False,
}

_lock = threading.Lock()


def data_dir() -> Path:
    """Where conversations, attachments and settings live (under ComfyUI's user dir)."""
    override = os.environ.get("COMFYUI_DUMMIES_DATA")
    if override:
        base = Path(override)
    else:
        import folder_paths  # type: ignore

        base = Path(folder_paths.get_user_directory()) / "for-dummies"
    base.mkdir(parents=True, exist_ok=True)
    return base


def settings_path() -> Path:
    return data_dir() / "settings.json"


def load_settings() -> dict[str, Any]:
    with _lock:
        p = settings_path()
        data: dict[str, Any] = {}
        if p.exists():
            try:
                data = json.loads(p.read_text("utf-8"))
            except Exception:
                data = {}
    merged = {**DEFAULT_SETTINGS, **data}
    merged["endpoints"] = [normalize_endpoint(e) for e in merged.get("endpoints", [])]
    return merged


DEFAULT_CONTEXT = 128000


def _posint(v: Any) -> int | None:
    try:
        n = int(v)
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


def normalize_endpoint(e: dict[str, Any]) -> dict[str, Any]:
    fmt = e.get("api_format", "openai_chat")
    if fmt not in API_FORMATS:
        fmt = "openai_chat"
    return {
        "id": e.get("id") or uuid.uuid4().hex[:10],
        "name": e.get("name") or "Endpoint",
        "api_format": fmt,
        "base_url": (e.get("base_url") or "").strip().rstrip("/"),
        "api_key": e.get("api_key") or "",
        "model": e.get("model") or "",
        "reasoning_effort": e.get("reasoning_effort") or "",
        "context_window": _posint(e.get("context_window")),   # None = infer from the model API
        "max_output_tokens": _posint(e.get("max_output_tokens")),
        "supports_images": bool(e.get("supports_images", True)),
        "supports_video": bool(e.get("supports_video", False)),
        "extra_headers": e.get("extra_headers") or {},
    }


# Security switches live in settings.json on the server. The HTTP API can read them and only changes them when the operator
# started ComfyUI with DUMMIES_GUI_ALLOW_SECURITY_CHANGES=1.
SECURITY_KEYS = ("allow_hf_downloads", "allow_url_downloads", "allow_delete_workflows", "allow_delete_models", "allow_web_search")


def security_editable() -> bool:
    """Operator opt-in: with DUMMIES_GUI_ALLOW_SECURITY_CHANGES=1 the Settings page may change the Security switches."""
    return os.environ.get("DUMMIES_GUI_ALLOW_SECURITY_CHANGES", "").strip().lower() in ("1", "true", "yes", "on")


def _same_url(a: str, b: str) -> bool:
    return (a or "").strip().rstrip("/").lower() == (b or "").strip().rstrip("/").lower()


def stored_key_for(endpoint_id: str | None, base_url: str) -> str:
    """The saved API key of endpoint `endpoint_id`, but only if `base_url` is the URL it was saved with."""
    stored = next((e for e in load_settings()["endpoints"] if e["id"] == endpoint_id), None)
    return stored["api_key"] if stored and _same_url(stored["base_url"], base_url) else ""


def save_settings(new: dict[str, Any]) -> dict[str, Any]:
    """Merge client-supplied settings; masked API keys keep their stored value."""
    old = load_settings()
    endpoints = []
    for raw in new["endpoints"] if "endpoints" in new else old["endpoints"]:
        e = normalize_endpoint(raw)
        if e["api_key"] == SECRET_MASK:
            e["api_key"] = stored_key_for(e["id"], e["base_url"])   # a saved key never follows a changed URL
        endpoints.append(e)
    out = {**old, **{k: v for k, v in new.items() if k in DEFAULT_SETTINGS and (k not in SECURITY_KEYS or security_editable())}}
    if out.get("hf_token") == SECRET_MASK:
        out["hf_token"] = old.get("hf_token", "")
    out["endpoints"] = endpoints
    ids = {e["id"] for e in endpoints}
    if out.get("default_endpoint") not in ids:
        out["default_endpoint"] = None
    if out.get("active_endpoint") not in ids:
        out["active_endpoint"] = endpoints[0]["id"] if endpoints else None
    with _lock:
        p = settings_path()
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(out, indent=2), "utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        tmp.replace(p)
    return out


def public_settings(s: dict[str, Any] | None = None) -> dict[str, Any]:
    s = s or load_settings()
    out = json.loads(json.dumps(s))
    for e in out["endpoints"]:
        if e["api_key"]:
            e["api_key"] = SECRET_MASK
    if out.get("hf_token"):
        out["hf_token"] = SECRET_MASK
    out["security_editable"] = security_editable()
    return out


def get_endpoint(endpoint_id: str | None = None, *, fallback: bool | None = None) -> dict[str, Any] | None:
    s = load_settings()
    if fallback is None:
        fallback = not endpoint_id
    eid = endpoint_id or s.get("active_endpoint")
    for e in s["endpoints"]:
        if e["id"] == eid:
            return e
    return (s["endpoints"][0] if s["endpoints"] else None) if fallback else None
