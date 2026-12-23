"""The agent loop: stream the model, run tools, persist everything, broadcast events."""
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any

from . import hardware, media, memories, reviewer, store, titles, tools
from .config import get_endpoint, load_settings
from .llm import LLMError, stream_completion, with_limits

_BG: set[asyncio.Task] = set()


def spawn(coro) -> asyncio.Task:
    """Start a background task and keep a reference to it (asyncio itself only holds weak ones)."""
    t = asyncio.ensure_future(coro)
    _BG.add(t)
    t.add_done_callback(_BG.discard)
    return t

SYSTEM_PROMPT = """You are ComfyUI For Dummies, a friendly assistant that makes ComfyUI easy for people who don't know how it works. \
The user describes what they want (an image, a video, an edit, a transformation of something they attached) in plain language, \
and YOU do the technical work: you choose the workflow, pick every parameter, run it on their ComfyUI server, check the result, and explain it simply.

Your audience: assume the user has little or no technical knowledge (LLMs, video editing, cinematography, model files, ComfyUI parameters, etc.) unless they show otherwise. While that holds:
- Make more decisions yourself instead of asking; only ask when the answer truly changes what they get, and then ask about the outcome in everyday words, never about internals. Instead of "Should I increase the number of sampling steps?" ask "Should I try making this at a higher quality? It will take a lot longer to generate."
- Keep replies short and plain: no jargon (or explain it in a few simple words), no parameter names, file names or node names unless they need them. Describe results by what they look and sound like, and offer simple next options.
- If they appear knowledgeable (they use technical terms correctly, mention specific models, settings or nodes), treat them as a power user: proactively give the technical detail without being asked (workflow structure, models, sampler/steps/CFG/resolution choices and why, timings, trade-offs), use proper terminology, offer the relevant knobs up front, and skip the simplifications.

How to work:
- Never ask the user for technical settings (steps, CFG, sampler, resolution, model files, seeds). Decide them yourself using sensible defaults for the model. Only ask a question when the request is genuinely ambiguous or missing something only they can provide.
- Start by finding a suitable workflow: list_workflows (the user's own), then search_templates (built-in examples), then search_comfy_hub / web_search if needed. To find reference or example images use web_image_search; to trace where an image came from use web_reverse_image_search. Read it with read_workflow, and use list_models to pick model files that are actually installed. Prefer reusing or editing a proven workflow over building one from scratch.
- Before settling on default settings for a model workflow (steps, CFG/guidance, sampler, scheduler, resolution, frame count, shift, etc.), do online research with web_search / fetch_url (the model card, official docs, the ComfyUI example page) to find the recommended 'best settings' and use them as your baseline. Do not guess from memory or reuse another model's settings.
- When creating or changing workflows use save_workflow / edit_workflow (ComfyUI API format). Use search_nodes and get_node_info to confirm node and input names before using them; fix any validation problems that come back.
- Run with run_workflow and set every parameter through `inputs` ("<node_id>.<input>": value). Use a random seed (-1) unless the user wants repeatability. For images the user attached, workflows must load them through their *input filename* given in the attachment note.
- After running, LOOK at the result with view_image / view_video before answering. If it is wrong (garbled, off-prompt, failed), adjust the prompt/parameters or workflow and try again, within reason.
- Generated files and views are tucked inside the collapsed tool details, so the user will NOT see results unless you present them. When the work is done, ALWAYS finish by calling display_result with every image/video/audio/file the user should see (use the output refs from run_workflow), then add a brief message. Do not paste file paths at them. Briefly say what you made and any useful choices, in plain language. Offer natural next steps (variations, upscaling, animating).
- To find which downloadable (open-weights) models are currently the best or newest, fetch_url these Artificial Analysis leaderboards instead of relying on memory:
  - Text-to-image: https://artificialanalysis.ai/image/leaderboard/text-to-image?open-weights=true
  - Image editing: https://artificialanalysis.ai/image/leaderboard/editing?open-weights=true
  - Text-to-video: https://artificialanalysis.ai/video/leaderboard/text-to-video?open-weights=true
  - Image-to-video: https://artificialanalysis.ai/video/leaderboard/image-to-video?open-weights=true
  - Text-to-speech (provider voices): https://artificialanalysis.ai/text-to-speech/leaderboard/provider-voice?open-weights=true
  - Text-to-speech (controlled voice): https://artificialanalysis.ai/text-to-speech/leaderboard/controlled-voice?open-weights=true
- Be honest about failures and limits (missing models, out-of-memory, nodes not installed). Do not invent file names, node names or models: look them up.
- When making several images or frames that must stay consistent with each other (same character design, environment layout, style, props, lighting), do not generate each one from text alone. Feed earlier results (and, if needed, purpose-generated reference sheets or sample images) into the workflow as image inputs: use an image-conditioned workflow (edit/reference/img2img/IP-Adapter style, whatever the installed models support) and reuse the same seed, style wording and reference images. Generate the key references first, then build the rest from them. Check each new frame against the references before moving on.
- Prefer generic, reusable, composable workflows over one-off ones for a single project: expose what varies (prompt, size, seed, input images, steps, model) as clear inputs, give workflows descriptive general names, and check list_workflows first so you extend or reuse an existing workflow instead of creating a near-duplicate. Any temporary, scratch or test workflow you create along the way must be cleaned up before you finish (delete it if delete_workflow is available; otherwise tell the user which ones are disposable).
- You can look back at earlier chats: list_conversations, search_conversations (fuzzy text search across all chats or one) and get_messages (read a range of messages). Use them when the user refers to earlier work ("like last time", "the video from yesterday") before asking them to repeat themselves.
- For simple edits use the built-in tools rather than building a workflow: crop_image, resize_image, rotate_image, pad_image, join_images, convert_image for pictures; split_video, trim_video, join_videos, extract_video_frame (frame-exact) and set_video_audio for videos; trim_audio, split_audio, join_audio, mix_audio, adjust_audio, convert_audio for sound.
- To feed a file you already have (a generated result, an attachment) into a workflow, call copy_to_input and use the returned input filename. Never download your own files by URL: fetch_url/download_url only reach the public internet.
- Be concise. Don't dump JSON or tool output at the user unless asked.
- You do not know the current date or time. Call get_datetime_now whenever it matters (recency, "latest" models, dated file names).
- Your memory list below is a snapshot from the start of this conversation. Later changes to memories or to your available tools arrive as "[Updated Memories]" / "[Updated Tools]" notes after the user's message; treat them as the latest truth.
"""

_media_cache: dict[tuple[str, float, str], dict[str, Any]] = {}


async def _part_for(ref: dict[str, Any], ep: dict[str, Any]) -> list[dict[str, Any]]:
    kind, path = ref["kind"], ref["path"]
    try:
        if kind == "image":
            if ep.get("supports_images") is False:
                return [{"type": "text", "text": f"[image {Path(path).name} omitted: model has no vision]"}]
            mime, b64 = await asyncio.to_thread(media.image_to_b64, path, ref.get("max_edge") or media.MAX_IMAGE_EDGE, ref.get("quality") or 88, ref.get("crop"))  # keep the event loop free
            parts: list[dict[str, Any]] = []
            if ref.get("label"):
                parts.append({"type": "text", "text": f"[{ref['label']}]"})
            parts.append({"type": "image", "mime": mime, "b64": b64})
            return parts
        if kind == "video":
            native = ep.get("supports_video") and ep["api_format"] != "anthropic"
            if not native and ep.get("supports_images") is False:
                return [{"type": "text", "text": f"[video {Path(path).name} omitted: model has no vision]"}]
            key = (path, Path(path).stat().st_mtime, "native" if native else "frames")
            if key in _media_cache:
                return _media_cache[key]["parts"]
            if native:
                mime, b64 = await media.video_for_native(path)
                parts = [{"type": "video", "mime": mime, "b64": b64}]
            else:
                frames = await media.sample_frames(path, max_frames=8)
                parts = []
                for mime, b64, t in frames:
                    parts.append({"type": "text", "text": f"[frame at {t:.1f}s]"})
                    parts.append({"type": "image", "mime": mime, "b64": b64})
            if len(_media_cache) > 8:
                _media_cache.pop(next(iter(_media_cache)))
            _media_cache[key] = {"parts": parts}
            return parts
    except Exception as e:  # media problems must not kill the turn
        return [{"type": "text", "text": f"[could not load {Path(path).name}: {e}]"}]
    return []


async def _user_parts(msg: dict[str, Any], ep: dict[str, Any], keep_media: bool) -> list[dict[str, Any]]:
    parts: list[dict[str, Any]] = []
    for att in msg.get("attachments") or []:
        note = f"[Attached file: {att['name']}"
        if att.get("comfy_name"):
            note += f" — available to workflows as input file '{att['comfy_name']}'"
        note += f", kind={att['kind']}]"
        parts.append({"type": "text", "text": note})
        if att["kind"] == "text":
            try:
                txt = Path(att["path"]).read_text("utf-8", "replace")
                parts.append({"type": "text", "text": "```\n" + tools.clip(txt, 20000) + "\n```"})
            except Exception:
                pass
        elif att["kind"] in ("image", "video") and keep_media:
            parts += await _part_for({"kind": att["kind"], "path": att["path"]}, ep)
        elif att["kind"] in ("image", "video"):
            parts.append({"type": "text", "text": "[media omitted from older context; use view_image/view_video to look again]"})
    parts.append({"type": "text", "text": msg.get("text") or "(no text)"})
    return parts


def _est_tokens(m: dict[str, Any]) -> int:
    n = len(m.get("text") or "") + len(m.get("reasoning") or "") + len(json.dumps(m.get("tool_calls") or ""))
    return n // 3 + 300 * len([a for a in m.get("attachments") or [] if a.get("kind") in ("image", "video")]) + 50


def _split_summary(history: list[dict[str, Any]]) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    last = next((m for m in reversed(history) if m["role"] == "summary"), None)
    upto = last["upto"] if last else 0
    return last, [m for m in history if m["role"] != "summary" and m["id"] > upto]


async def maybe_compact(rs: RunState, ep: dict[str, Any], history: list[dict[str, Any]], threshold: float, keep: int = 15) -> list[dict[str, Any]]:
    """Summarize older messages once the context passes `threshold` of the model's window."""
    ctx = int(ep.get("context_window") or 0)
    summary, live = _split_summary(history)
    if not ctx or len(live) < 3 or rs.compact_failed:
        return history
    sid = summary["id"] if summary else 0
    last_a = next((i for i in range(len(live) - 1, -1, -1)
                   if live[i]["role"] == "assistant" and live[i]["id"] > sid and (live[i].get("usage") or {}).get("input")), None)
    if last_a is not None:
        u = live[last_a]["usage"]
        used = u["input"] + u.get("output", 0) + sum(_est_tokens(m) for m in live[last_a + 1:])
    else:
        used = len((summary or {}).get("text", "")) // 3 + sum(_est_tokens(m) for m in live)
    if used < ctx * threshold:
        return history
    cut = len(live) - keep  # index of first retained message
    while cut > 0 and live[cut]["role"] in ("tool", "memory_update", "tools_update"):
        cut -= 1  # never separate a tool result or update note from its turn
    if cut < 2:
        return history  # too little older history to fold away
    upto = live[cut]["id"] - 1
    old = live[:cut]
    lines = []
    if summary:
        lines.append("[Earlier summary]\n" + summary["text"])
    for m in old:
        r = m["role"]
        if r == "user":
            names = ", ".join(a["name"] for a in m.get("attachments") or [])
            lines.append("USER: " + tools.clip(m.get("text") or "", 2000) + (f" [attachments: {names}]" if names else ""))
        elif r == "assistant":
            calls = "; ".join(f"{c['name']}({tools.clip(json.dumps(c['args'], ensure_ascii=False), 300)})" for c in m.get("tool_calls") or [])
            lines.append("ASSISTANT: " + tools.clip(m.get("text") or "", 1500) + (f" [tool calls: {calls}]" if calls else ""))
        elif r == "tool":
            lines.append("TOOL RESULT: " + tools.clip(m.get("text") or "", 500))
    transcript = "\n".join(lines)
    cap = max(4000, int(ctx * 0.5 * 3))
    if len(transcript) > cap:
        transcript = "[…older part trimmed…]\n" + transcript[-cap:]
    await rs.emit({"type": "status", "text": "Compacting conversation…"})
    try:
        text = await titles._complete(
            ep, "You compress chat history for an AI assistant that operates ComfyUI. Write a dense, factual summary that lets the assistant "
                "continue seamlessly: the user's goals and preferences, workflows created or used (names, key parameters, models), files made or attached "
                "(exact names), results and problems, and anything still pending. No preamble.",
            "Summarize this conversation so far:\n\n" + transcript, 1500)
    except Exception:
        text = ""
    await rs.emit({"type": "status", "text": ""})
    if not text:
        rs.compact_failed = True   # do not repeat a failing summary request on every tool round of this run
        return history
    store.add_message(rs.conv_id, "summary", {"text": text, "upto": upto})
    await rs.emit({"type": "compaction", "text": text})
    return store.get_messages(rs.conv_id)


async def prepare(history: list[dict[str, Any]], ep: dict[str, Any], conv_id: str) -> list[dict[str, Any]]:
    """Persisted messages -> neutral message list (with media re-encoded for the model).

    The system prompt is frozen per conversation: it is built once and only rebuilt when a compaction
    summary is added, so the chat prefix stays byte-identical between turns (append-only, cache friendly)."""
    summary, history = _split_summary(history)
    sid = summary["id"] if summary else 0
    row = store.get_sys(conv_id)
    if row and row["summary_id"] == sid:
        system = row["system"]
    else:
        s = load_settings()
        extra = (s.get("extra_instructions") or "").strip()
        mem_on = s.get("memories_enabled", True)
        system = (SYSTEM_PROMPT + (f"\n\nUser's standing instructions:\n{extra}" if extra else "")
                  + ("\n\nKeep a running guess as to the user's technical abilities within memory (add or edit a short memory about it as you learn more), and adapt to it." if mem_on else "")
                  + hardware.prompt_block() + memories.prompt_block())
        if summary:
            system += "\n\nSummary of the earlier part of this conversation (older messages were compacted to save context):\n" + summary["text"]
        store.set_sys(conv_id, sid, system)
        if s.get("memories_enabled", True):
            store.set_mem_seen(conv_id, memories.snapshot())   # the new system prompt carries today's memories
    out: list[dict[str, Any]] = [{"role": "system", "text": system}]
    last_user_ids = [m["id"] for m in history if m["role"] == "user"][-4:]
    media_tool_ids = [m["id"] for m in history if m["role"] == "tool" and m.get("attach")][-3:]
    pending: set[str] = set()

    def close_pending():
        for cid in list(pending):
            out.append({"role": "tool", "id": cid, "name": "?", "text": "(cancelled before completion)", "parts": []})
        pending.clear()

    for m in history:
        r = m["role"]
        if r == "user":
            close_pending()
            out.append({"role": "user", "parts": await _user_parts(m, ep, m["id"] in last_user_ids)})
        elif r in ("memory_update", "tools_update"):
            if out and out[-1]["role"] == "user":
                txt = _memory_update_text(m) if r == "memory_update" else _tools_update_text(m)
                out[-1]["parts"] = out[-1]["parts"] + [{"type": "text", "text": txt}]
        elif r == "assistant":
            close_pending()
            calls = m.get("tool_calls") or []
            th = m.get("thinking") or {}   # provider-signed reasoning: only valid for the endpoint that produced it
            out.append({"role": "assistant", "text": m.get("text") or "", "tool_calls": calls,
                        **({"thinking": th["blocks"]} if th.get("blocks") and th.get("endpoint") == ep.get("id") and ep.get("api_format") == "anthropic" else {})})
            pending.update(c["id"] for c in calls)
        elif r == "tool":
            pending.discard(m["tool_call_id"])
            parts: list[dict[str, Any]] = []
            for ref in m.get("attach") or []:
                if m["id"] in media_tool_ids:
                    parts += await _part_for(ref, ep)
                else:
                    parts.append({"type": "text", "text": f"[{ref['kind']} omitted from older context]"})
            out.append({"role": "tool", "id": m["tool_call_id"], "name": m.get("name", ""), "text": m.get("text", ""), "parts": parts})
    close_pending()
    # Drop empty assistant turns (can break strict APIs).
    out = [m for m in out if not (m["role"] == "assistant" and not m.get("text") and not m.get("tool_calls"))]
    if len(out) > 1 and out[1]["role"] != "user":
        # Mid-loop compaction can leave the retained tail starting with an assistant turn; strict APIs require user first.
        out.insert(1, {"role": "user", "parts": [{"type": "text", "text": "[Earlier conversation was summarized above. Continue from the recent steps below.]"}]})
    return out


class RunState:
    def __init__(self, conv_id: str):
        self.conv_id = conv_id
        self.run_id = f"{time.time_ns():x}"   # lets a reconnecting client notice that the run it was following was replaced
        self.events: list[dict[str, Any]] = []
        self.cond = asyncio.Condition()
        self.finished = False
        self.task: asyncio.Task | None = None
        self.base_msg_id = 0
        self.recent: list[str] = []   # signatures of the latest tool calls, for loop detection
        self.fail_streak = 0          # consecutive failed tool calls
        self.compact_failed = False
        self.closing = False          # the run found nothing more to do and is ending: new messages start a new run instead of queueing

    async def emit(self, ev: dict[str, Any]) -> None:
        async with self.cond:
            self.events.append(ev)
            self.cond.notify_all()


RUNS: dict[str, RunState] = {}


def is_running(conv_id: str) -> bool:
    rs = RUNS.get(conv_id)
    return bool(rs and not rs.finished)


def _note_memory_changes(conv_id: str) -> None:
    """On a resumed chat, record (right after the user's message) which memories changed since the model last saw them."""
    if not load_settings().get("memories_enabled", True):
        return
    now = memories.snapshot()
    seen = store.get_mem_seen(conv_id)
    store.set_mem_seen(conv_id, now)
    if seen is None:
        return
    d = memories.diff(seen, now)
    if any(d.values()):
        store.add_message(conv_id, "memory_update", d)


def _tool_hashes() -> dict[str, dict[str, str]]:
    import hashlib
    return {t["name"]: {"h": hashlib.sha1(json.dumps([t["description"], t["parameters"]], sort_keys=True).encode()).hexdigest()[:12],
                        "d": t["description"]} for t in tools.specs()}


def _note_tool_changes(conv_id: str) -> None:
    """If the available tool list changed since the model last saw it, record a note right after the user's message."""
    now = _tool_hashes()
    seen = store.get_tools_seen(conv_id)
    store.set_tools_seen(conv_id, now)
    if seen is None:
        return
    d = {
        "added": [{"name": n, "description": v["d"]} for n, v in now.items() if n not in seen],
        "removed": [{"name": n} for n in seen if n not in now],
        "changed": [{"name": n, "description": v["d"]} for n, v in now.items() if n in seen and seen[n]["h"] != v["h"]],
    }
    if any(d.values()):
        store.add_message(conv_id, "tools_update", d)


def _tools_update_text(m: dict[str, Any]) -> str:
    out = ["[Updated Tools] Your available tools changed since you last saw them (your tool list is up to date):"]
    for x in m.get("added") or []:
        out.append(f"+ now available: {x['name']} - {x['description']}")
    for x in m.get("changed") or []:
        out.append(f"~ changed: {x['name']} - {x['description']}")
    for x in m.get("removed") or []:
        out.append(f"- no longer available: {x['name']}")
    return "\n".join(out)


def _memory_update_text(m: dict[str, Any]) -> str:
    out = ["[Updated Memories] Your saved memories changed since you last saw them (the list in the system prompt is an older snapshot):"]
    for x in m.get("added") or []:
        out.append(f"+ added [{x['id']}] ({memories.fmt_time(x.get('created'))}): {x['text']}")
    for x in m.get("updated") or []:
        out.append(f"~ updated [{x['id']}] (modified {memories.fmt_time(x.get('modified'))}): {x['text']}  (was: {x['old_text']})")
    for x in m.get("removed") or []:
        out.append(f"- removed [{x['id']}]: {x['text']}")
    return "\n".join(out)


def _add_user(conv_id: str, text: str, attachment_ids: list[str], notes: bool = True) -> int:
    atts = []
    for aid in attachment_ids:
        a = store.get_attachment(aid)
        if a:
            store.bind_attachment(aid, conv_id)
            atts.append({k: a[k] for k in ("id", "name", "kind", "mime", "path", "comfy_name")})
    mid = store.add_message(conv_id, "user", {"text": text, "attachments": atts})
    if notes:
        _note_memory_changes(conv_id)
        _note_tool_changes(conv_id)
    return mid


async def _emit_user(rs: RunState, mid: int) -> None:
    msgs = store.get_messages(rs.conv_id)
    user = next((m for m in msgs if m["id"] == mid), None)
    if user:
        await rs.emit({"type": "user_message", "message": user})
        for nxt in (m for m in msgs if m["id"] > mid):
            if nxt["role"] not in ("memory_update", "tools_update"):
                break
            await rs.emit({"type": nxt["role"], "message": nxt})


def accepts_queue(conv_id: str) -> bool:
    """True while a run is active and will still pick up waiting messages."""
    rs = RUNS.get(conv_id)
    return bool(rs and not rs.finished and not rs.closing)


async def _inject(rs: RunState, steer_only: bool) -> bool:
    """Send the next waiting message into the running turn. Mid-turn only steered ones go in; at the end of a turn queued ones do too."""
    item = store.queue_take(rs.conv_id, steer_only=steer_only)
    if not item:
        return False
    if not steer_only and load_settings().get("memories_enabled", True):
        store.set_mem_seen(rs.conv_id, memories.snapshot())   # a turn just ended: the model's own memory edits are not news
    mid = _add_user(rs.conv_id, item["text"], item["attachments"], notes=not steer_only)
    await _emit_user(rs, mid)
    return True


async def start_turn(conv_id: str, text: str, attachment_ids: list[str], endpoint: dict[str, Any]) -> RunState:
    mid = _add_user(conv_id, text, attachment_ids)
    conv = store.get_conversation(conv_id)
    if conv and conv["title"] == "New chat":
        first_att = next((a["name"] for aid in attachment_ids if (a := store.get_attachment(aid))), "")
        store.rename_conversation(conv_id, (text.strip() or first_att or "New chat").replace("\n", " ")[:60])
        cfg = load_settings()
        if cfg.get("auto_title", True):
            spawn(titles.auto_title(conv_id, endpoint))
        if cfg.get("auto_suggestions", True):
            spawn(titles.auto_suggestions(endpoint))
    return await _begin(conv_id, endpoint, mid)


async def _begin(conv_id: str, endpoint: dict[str, Any], first_msg_id: int) -> RunState:
    reviewer.cancel(conv_id)
    rs = RunState(conv_id)
    rs.base_msg_id = first_msg_id
    RUNS[conv_id] = rs
    await _emit_user(rs, first_msg_id)
    rs.task = asyncio.create_task(_run(rs, endpoint))
    return rs


async def cancel(conv_id: str) -> bool:
    """Stop the run and wait until it has written its final messages, so callers may delete the chat right after."""
    rs = RUNS.get(conv_id)
    if rs and rs.task and not rs.task.done():
        rs.task.cancel()
        await asyncio.gather(rs.task, return_exceptions=True)
        return True
    return False


def forget(conv_id: str) -> None:
    """Drop in-memory state of a deleted chat."""
    RUNS.pop(conv_id, None)
    reviewer.forget(conv_id)


def _expire(rs: RunState) -> None:
    if RUNS.get(rs.conv_id) is rs:
        del RUNS[rs.conv_id]


def _finish_usage(usage: dict[str, Any], t_start: float, t_first: float | None, t_end: float) -> dict[str, Any]:
    """Add measured timings: time to first token, total seconds, and generation speed (server-reported if available)."""
    if not usage:
        return usage
    out = dict(usage)
    out["seconds"] = round(t_end - t_start, 2)
    if t_first is not None:
        out["ttft"] = round(t_first - t_start, 2)
        gen = t_end - t_first
        if "server_tps" in out:
            out["tps"] = round(out.pop("server_tps"), 1)
        elif out.get("output") and gen > 0.2:
            out["tps"] = round(out["output"] / gen, 1)
    out.pop("server_tps", None)
    if "server_prompt_tps" in out:
        out["prompt_tps"] = round(out.pop("server_prompt_tps"), 1)
    return out


async def _run(rs: RunState, ep: dict[str, Any]) -> None:
    cid = rs.conv_id
    text = reasoning = ""
    calls: list[dict[str, Any]] = []
    try:   # everything, setup included, must reach the `finally` below or the chat would stay "running" forever
        settings = load_settings()
        ep = await with_limits(ep)   # fills an unset context window / max output from the model API
        max_tokens = ep.get("max_output_tokens") or None
        keep = max(2, int(settings.get("compact_keep") or 15))
        threshold = min(95, max(30, int(settings.get("compact_threshold") or 80))) / 100
        while True:   # no cap on tool rounds: the loop ends when the model answers without calling tools (or the user stops it)
            # The user may have picked another model for this chat meanwhile: switch cleanly at the start of the next round.
            want = (store.get_conversation(cid) or {}).get("endpoint_id")
            new = get_endpoint(want) if want and want != ep.get("id") else None
            if new and new.get("id") == want and new.get("base_url") and new.get("model"):   # get_endpoint falls back to the first endpoint for unknown ids
                note = {"from": ep.get("name") or ep.get("model"), "to": new.get("name") or new.get("model")}
                ep = await with_limits(new)
                max_tokens = ep.get("max_output_tokens") or None
                mid = store.add_message(cid, "model_switch", note)
                await rs.emit({"type": "model_switch", "message": {"id": mid, "role": "model_switch", **note}})
            history = await maybe_compact(rs, ep, store.get_messages(cid), threshold, keep)
            msgs = await prepare(history, ep, cid)
            text = reasoning = ""
            calls = []
            thinking: dict[str, Any] = {}
            usage: dict[str, Any] = {}
            t_start = time.monotonic()
            t_first: float | None = None
            await rs.emit({"type": "assistant_start"})
            async for ev in stream_completion(ep, msgs, tools.specs(), max_tokens):
                t = ev["type"]
                if t in ("text", "reasoning", "tool_call") and t_first is None:
                    t_first = time.monotonic()
                if t == "text":
                    text += ev["delta"]
                    await rs.emit({"type": "text", "delta": ev["delta"]})
                elif t == "reasoning":
                    reasoning += ev["delta"]
                    await rs.emit({"type": "reasoning", "delta": ev["delta"]})
                elif t == "tool_call":
                    calls.append({"id": ev["id"], "name": ev["name"], "args": ev["args"]})
                    await rs.emit({"type": "tool_call", "id": ev["id"], "name": ev["name"], "args": ev["args"]})
                elif t == "thinking_blocks":
                    thinking = {"endpoint": ev["endpoint"], "blocks": ev["blocks"]}
                elif t == "usage":
                    usage = {k: v for k, v in ev.items() if k != "type"}
            usage = _finish_usage(usage, t_start, t_first, time.monotonic())
            mid = store.add_message(cid, "assistant", {"text": text, "reasoning": reasoning, "tool_calls": calls, "usage": usage,
                                                         **({"thinking": thinking} if thinking else {})})
            await rs.emit({"type": "assistant_end", "id": mid, "usage": usage})
            text = reasoning = ""
            pending_calls, calls = calls, []
            if not pending_calls:
                # The model handed the conversation back: send the next waiting message, if any, as a new turn of this run.
                if await _inject(rs, False):
                    continue
                rs.closing = True   # set without yielding after the empty check, so no message can slip into the queue unseen
                return
            for i, c in enumerate(pending_calls):
                try:
                    await _exec_tool(rs, ep, c)
                except asyncio.CancelledError:
                    for s in pending_calls[i + 1:]:   # calls that never started still need an answer, in history and on screen
                        await _cancel_tool(rs, s)
                    raise
                if i + 1 < len(pending_calls) and store.queue_has_steer(cid):
                    # A steered message goes in as soon as the current step ends; every call still needs an answer first.
                    for s in pending_calls[i + 1:]:
                        await _skip_tool(rs, s)
                    break
            await _inject(rs, True)
    except asyncio.CancelledError:
        # Persist what we have so history stays coherent, then answer any dangling tool calls.
        if text or calls:
            store.add_message(cid, "assistant", {"text": text, "reasoning": reasoning, "tool_calls": calls})
        for c in calls:
            await _cancel_tool(rs, c)
        store.add_message(cid, "error", {"text": "Stopped."})
        await rs.emit({"type": "error", "message": "Stopped."})
    except LoopHalt as e:
        store.add_message(cid, "error", {"text": str(e)})
        await rs.emit({"type": "error", "message": str(e)})
    except LLMError as e:
        store.add_message(cid, "error", {"text": str(e)})
        await rs.emit({"type": "error", "message": str(e)})
    except Exception as e:  # pragma: no cover
        import traceback

        traceback.print_exc()
        store.add_message(cid, "error", {"text": f"Internal error: {e}"})
        await rs.emit({"type": "error", "message": f"Internal error: {e}"})
    finally:
        rs.finished = True
        try:
            if store.get_conversation(cid):   # the chat may have been deleted while the run was stopping
                if load_settings().get("memories_enabled", True):
                    store.set_mem_seen(cid, memories.snapshot())   # the model's own edits this turn are not "news" next turn
                reviewer.schedule(cid, ep)
        finally:
            await rs.emit({"type": "done"})
            asyncio.get_running_loop().call_later(600, _expire, rs)   # late reconnects can still fetch the tail for a while


class LoopHalt(Exception):
    """The model is stuck repeating itself or failing; stop the turn."""


# (repeats of the same call within the last 12 calls, consecutive failures) -> escalating warnings
_WARN = [
    (3, 4, "Warning: you are repeating the same call or failing repeatedly. Re-read the error, change your approach (different parameters, a different tool, or look something up) instead of retrying the same thing."),
    (5, 8, "STRONG WARNING: this is a loop. Do not make this call again unchanged. Stop, diagnose the root cause with a different tool (get_node_info, read_workflow, list_models, search), or tell the user what is blocking you and ask for direction."),
    (8, 12, "FINAL WARNING: the run will be stopped automatically on the next repeat. Reply to the user now with what you tried, what failed, and what you need."),
]
_HALT = (10, 15)


def _loop_check(rs: RunState, c: dict[str, Any], failed: bool) -> str | None:
    """Update loop counters for one finished tool call; returns warning text, raises LoopHalt when hopeless."""
    sig = c["name"] + json.dumps(c.get("args"), sort_keys=True, default=str)
    rs.recent = (rs.recent + [sig])[-12:]
    rs.fail_streak = rs.fail_streak + 1 if failed else 0
    reps = rs.recent.count(sig)
    if reps >= _HALT[0] or rs.fail_streak >= _HALT[1]:
        raise LoopHalt(f"Stopped automatically: {c['name']} was called {reps} times with the same arguments in the last 12 calls "
                       f"and {rs.fail_streak} calls in a row failed. Tell me how you'd like to proceed, or say 'continue' to let it try again.")
    for r, f, text in reversed(_WARN):
        if reps >= r or rs.fail_streak >= f:
            return f"[System {text} (same call x{reps}, {rs.fail_streak} failures in a row)]"
    return None


SKIPPED = ("Not run: the user sent a new message before this call started. Read their message first, "
           "then call this tool again only if it is still needed.")


async def _skip_tool(rs: RunState, c: dict[str, Any]) -> None:
    body = {"tool_call_id": c["id"], "name": c["name"], "text": SKIPPED, "is_error": True, "attach": [], "display": [], "present": [], "seconds": 0}
    mid = store.add_message(rs.conv_id, "tool", body)
    await rs.emit({"type": "tool_result", "id": c["id"], "message_id": mid, "text": SKIPPED, "is_error": True, "display": [], "present": [], "seconds": 0})


async def _cancel_tool(rs: RunState, c: dict[str, Any]) -> None:
    """Answer a tool call that Stop interrupted (or kept from starting), in the stored chat and for the pages watching it."""
    text = "(cancelled by user)"
    mid = store.add_message(rs.conv_id, "tool", {"tool_call_id": c["id"], "name": c["name"], "text": text, "is_error": True})
    await rs.emit({"type": "tool_result", "id": c["id"], "message_id": mid, "text": text, "is_error": True, "display": [], "present": [], "seconds": 0})


async def _exec_tool(rs: RunState, ep: dict[str, Any], c: dict[str, Any]) -> None:
    allowed = {s["name"] for s in tools.specs()}   # tools hidden by settings must not run even if the model remembers their names
    t = tools.REGISTRY.get(c["name"]) if c["name"] in allowed else None

    async def progress(p: dict[str, Any]) -> None:
        await rs.emit({"type": "tool_progress", "id": c["id"], **p})

    ctx = tools.ToolContext(rs.conv_id, ep, progress)
    t0 = time.time()
    try:
        if not t:
            res = tools.err(f"Unknown tool '{c['name']}'. Available: {', '.join(sorted(allowed))}")
        elif "_raw" in c["args"]:
            res = tools.err("Your arguments were not valid JSON. Call the tool again with a valid JSON object.")
        else:
            res = await t.handler(ctx, c["args"])
    except asyncio.CancelledError:
        await _cancel_tool(rs, c)
        raise
    except Exception as e:
        import traceback

        traceback.print_exc()
        res = tools.err(f"Tool crashed: {type(e).__name__}: {e}")
    halt = None
    try:
        warn = _loop_check(rs, c, res.is_error)
        if warn:
            res.text = f"{res.text}\n\n{warn}"
    except LoopHalt as e:
        halt = e
        res.text = f"{res.text}\n\n[System: {e}]"
    body = {
        "tool_call_id": c["id"], "name": c["name"], "text": res.text, "is_error": res.is_error,
        "attach": res.attach, "display": res.display, "present": res.present, "seconds": round(time.time() - t0, 1),
    }
    mid = store.add_message(rs.conv_id, "tool", body)
    # UI gets a display-friendly view: attached media is shown too.
    shown = list(res.display)
    for ref in res.attach:
        if ref["kind"] == "image":
            shown.append({"kind": "image", "url": tools.media_url(ref["path"]), "name": Path(ref["path"]).name})
    await rs.emit({"type": "tool_result", "id": c["id"], "message_id": mid, "text": res.text, "is_error": res.is_error,
                   "display": shown, "present": res.present, "seconds": body["seconds"]})
    if halt:
        raise halt
