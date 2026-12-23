"""HTTP API + static UI, mounted under /simple on the ComfyUI server."""
from __future__ import annotations

import json
import mimetypes
import time
import urllib.parse
from pathlib import Path

from aiohttp import web

from . import agent, config, llm, store, titles, tools

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "static"


def _json(data, status=200):
    return web.json_response(data, status=status, dumps=lambda o: json.dumps(o, ensure_ascii=False))


def _public_msg(m: dict) -> dict:
    """Message as the UI needs it (rebuild display media for tool/user messages)."""
    m = dict(m)
    if m["role"] == "tool":
        shown = list(m.get("display") or [])
        for ref in m.get("attach") or []:
            if ref["kind"] == "image":
                shown.append({"kind": "image", "url": tools.media_url(ref["path"]), "name": Path(ref["path"]).name})
        m["display"] = shown
        m.pop("attach", None)
    if m["role"] == "user":
        m["attachments"] = [
            {"id": a["id"], "name": a["name"], "kind": a["kind"], "url": tools.media_url("att:" + a["id"])}
            for a in m.get("attachments") or []
        ]
    return m


def register(routes: web.RouteTableDef) -> None:
    @routes.get("/simple")
    async def _redir(request):
        raise web.HTTPFound("/simple/")

    @routes.get("/simple/")
    async def index(request):
        return web.FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})

    @routes.get("/simple/sw.js")
    async def sw(request):
        return web.FileResponse(STATIC / "sw.js", headers={"Cache-Control": "no-cache", "Content-Type": "text/javascript"})

    routes.static("/simple/static", str(STATIC), follow_symlinks=True)

    # ------------------------------------------------------------ settings
    @routes.get("/simple/api/settings")
    async def get_settings(request):
        return _json(config.public_settings())

    @routes.put("/simple/api/settings")
    async def put_settings(request):
        saved = config.save_settings(await request.json())
        return _json(config.public_settings(saved))

    @routes.post("/simple/api/endpoint-models")
    async def endpoint_models(request):
        body = await request.json()
        ep = config.normalize_endpoint(body)
        if ep["api_key"] in (config.SECRET_MASK, ""):
            ep["api_key"] = config.stored_key_for(body.get("id"), ep["base_url"])
        try:
            return _json({"models": await llm.list_models(ep)})
        except Exception as e:
            return _json({"error": str(e)}, 502)

    @routes.get("/simple/api/endpoint-limits")
    async def endpoint_limits(request):
        ep = config.get_endpoint(request.query.get("id"))
        if not ep:
            return _json({"error": "unknown endpoint"}, 404)
        full = await llm.with_limits(ep)
        return _json({"context_window": full["context_window"], "max_output_tokens": full["max_output_tokens"],
                      "context_inferred": not ep.get("context_window")})

    # ------------------------------------------------------------ conversations
    @routes.get("/simple/api/conversations")
    async def list_convs(request):
        return _json([{**c, "running": agent.is_running(c["id"])} for c in store.list_conversations()])

    @routes.post("/simple/api/conversations")
    async def new_conv(request):
        return _json(store.create_conversation())

    @routes.get("/simple/api/conversations/{cid}")
    async def get_conv(request):
        cid = request.match_info["cid"]
        c = store.get_conversation(cid)
        if not c:
            return _json({"error": "not found"}, 404)
        running = agent.is_running(cid)
        msgs = store.get_messages(cid)
        if running:  # the live run replays its own events, so hide its persisted messages
            base = agent.RUNS[cid].base_msg_id
            msgs = [m for m in msgs if m["id"] < base]
        return _json({**c, "running": running, "messages": [_public_msg(m) for m in msgs], "queue": _queue(cid)})

    @routes.patch("/simple/api/conversations/{cid}")
    async def patch_conv(request):
        body = await request.json()
        cid = request.match_info["cid"]
        if "pinned" in body:
            store.set_pinned(cid, bool(body["pinned"]))
        if body.get("endpoint_id") and config.get_endpoint(body["endpoint_id"]):
            store.set_endpoint(cid, body["endpoint_id"])
        if "archived" in body:
            store.set_archived(cid, bool(body["archived"]))
        if "title" in body:
            store.rename_conversation(cid, body.get("title", ""))
        return _json({"ok": True})

    @routes.post("/simple/api/conversations/{cid}/fork")
    async def fork_conv(request):
        """Clone the chat up to a message. whole_turn also keeps the rest of that turn (the reply to that user message)."""
        cid = request.match_info["cid"]
        c = store.get_conversation(cid)
        if not c:
            return _json({"error": "not found"}, 404)
        body = await request.json()
        msgs = store.get_messages(cid)
        i = next((k for k, m in enumerate(msgs) if m["id"] == body.get("message_id")), None)
        if i is None or msgs[i]["role"] != "user":
            return _json({"error": "That message no longer exists."}, 404)
        if body.get("whole_turn"):
            while i + 1 < len(msgs) and msgs[i + 1]["role"] != "user":
                i += 1
            if agent.is_running(cid) and i == len(msgs) - 1:
                return _json({"error": "That reply is still being written. Fork it once it has finished."}, 409)
        title = c["title"] if c["title"] == "New chat" else (c["title"][:110] + " (fork)")
        return _json(store.fork_conversation(cid, msgs[i]["id"], title))

    @routes.post("/simple/api/conversations/{cid}/auto-rename")
    async def auto_rename(request):
        cid = request.match_info["cid"]
        if not store.get_conversation(cid):
            return _json({"error": "not found"}, 404)
        try:
            body = await request.json() if request.can_read_body else {}
            title = await titles.generate_title(cid, _endpoint(body))
        except web.HTTPException:
            raise
        except Exception as e:
            return _json({"error": f"Could not generate a title: {e}"}, 502)
        if not title:
            return _json({"error": "This chat has no user messages yet."}, 400)
        store.rename_conversation(cid, title)
        return _json({"title": title})

    @routes.get("/simple/api/memories")
    async def get_memories(request):
        from . import memories
        return _json(memories.list_memories())

    @routes.patch("/simple/api/memories/{mid}")
    async def edit_memory(request):
        from . import memories
        body = await request.json()
        text = str(body.get("text") or "").strip()
        if not text:
            return _json({"error": "A memory can't be empty. Remove it instead."}, status=400)
        try:
            ok = memories.edit(request.match_info["mid"], text)
        except ValueError as e:
            return _json({"error": str(e)}, status=400)
        return _json({"ok": ok}) if ok else _json({"error": "That memory no longer exists."}, status=404)

    @routes.delete("/simple/api/memories/{mid}")
    async def del_memory(request):
        from . import memories
        return _json({"ok": memories.remove(request.match_info["mid"])})

    @routes.get("/simple/api/suggestions")
    async def suggestions(request):
        return _json(titles.cached_suggestions())

    @routes.delete("/simple/api/conversations/{cid}")
    async def del_conv(request):
        cid = request.match_info["cid"]
        await agent.cancel(cid)   # waits for the run to write its last messages
        store.delete_conversation(cid)
        agent.forget(cid)
        return _json({"ok": True})

    def _queue(cid):
        out = []
        for q in store.queue_list(cid):
            atts = [a for a in (store.get_attachment(i) for i in q["attachments"]) if a]
            out.append({"id": q["id"], "text": q["text"], "mode": q["mode"], "attachments": [{"name": a["name"], "kind": a["kind"]} for a in atts]})
        return out

    @routes.get("/simple/api/conversations/{cid}/queue")
    async def get_queue(request):
        return _json({"queue": _queue(request.match_info["cid"])})

    @routes.delete("/simple/api/conversations/{cid}/queue/{qid}")
    async def del_queue(request):
        cid, qid = request.match_info["cid"], request.match_info["qid"]
        if qid.isdigit():
            store.queue_take(cid, int(qid))
        return _json({"queue": _queue(cid)})

    @routes.post("/simple/api/conversations/{cid}/queue/{qid}/steer")
    async def steer_queue(request):
        """Turn a queued message into a steered one. With no run active, it is sent right away."""
        cid, qid = request.match_info["cid"], request.match_info["qid"]
        if not qid.isdigit() or not store.get_conversation(cid):
            return _json({"error": "not found"}, 404)
        started = False
        if agent.accepts_queue(cid):
            store.queue_set_mode(cid, int(qid), "steer")
        else:
            body = await request.json() if request.can_read_body else {}
            ep = _endpoint(body, cid)
            await _settle(cid)
            item = store.queue_take(cid, int(qid))
            if item:
                await agent.start_turn(cid, item["text"], item["attachments"], ep)
                started = True
        return _json({"queue": _queue(cid), "started": started})

    async def _settle(cid):
        """Wait out a run that is already ending."""
        rs = agent.RUNS.get(cid)
        if rs and rs.task and not rs.finished:
            await asyncio.gather(rs.task, return_exceptions=True)

    def _endpoint(body, cid=None):
        # Model choice is per chat: explicit request value, else the one this chat last used, else the default.
        conv = store.get_conversation(cid) if cid else None
        ep = (
            (config.get_endpoint(body["endpoint_id"]) if body.get("endpoint_id") else None)
            or (config.get_endpoint(conv["endpoint_id"]) if conv and conv.get("endpoint_id") else None)
            or config.get_endpoint()
        )
        if not ep or not ep["base_url"] or not ep["model"]:
            raise web.HTTPBadRequest(text=json.dumps({"error": "No model endpoint configured. Open Settings to add one."}),
                                     content_type="application/json")
        return ep

    @routes.post("/simple/api/conversations/{cid}/messages")
    async def send(request):
        cid = request.match_info["cid"]
        if not store.get_conversation(cid):
            return _json({"error": "not found"}, 404)
        body = await request.json()
        text = (body.get("text") or "").strip()
        if not text and not body.get("attachments"):
            return _json({"error": "empty message"}, 400)
        if agent.is_running(cid):
            if body.get("edit_from"):
                return _json({"error": "The assistant is still working. Stop it before editing a message."}, 409)
            if agent.accepts_queue(cid):   # mid-run: wait in the queue (default) or steer the run after its current step
                aids = [a for a in body.get("attachments") or [] if store.get_attachment(a)]
                for a in aids:
                    store.bind_attachment(a, cid)
                store.queue_add(cid, text, aids, body.get("mode") or "queue")
                return _json({"ok": True, "queued": True, "queue": _queue(cid)}, 202)
            await _settle(cid)
        ep = _endpoint(body, cid)   # validate everything before the edit below destroys history
        ef = body.get("edit_from")
        if ef:  # editing an earlier user message: drop it and everything after it, then send the new version
            msgs = store.get_messages(cid)
            if not str(ef).isdigit() or not any(m["id"] == int(ef) and m["role"] == "user" for m in msgs):
                return _json({"error": "message to edit not found"}, 404)
            store.delete_messages_from(cid, int(ef))
            if any(
                m["id"] >= int(ef)
                and (
                    m["role"] in ("memory_update", "tools_update")
                    or (m["role"] == "tool" and m.get("name") in ("add_memory", "edit_memory", "remove_memory"))
                )
                for m in msgs
            ):
                # The removed notes told the model about memory/tool changes its frozen system prompt predates: rebuild the prompt.
                store.clear_sys(cid)
        store.set_endpoint(cid, ep["id"])
        await agent.start_turn(cid, text, body.get("attachments") or [], ep)
        return _json({"ok": True}, 202)

    @routes.post("/simple/api/conversations/{cid}/cancel")
    async def cancel(request):
        return _json({"cancelled": await agent.cancel(request.match_info["cid"])})

    @routes.get("/simple/api/conversations/{cid}/stream")
    async def stream(request):
        cid = request.match_info["cid"]
        rs = agent.RUNS.get(cid)
        resp = web.StreamResponse(headers={
            "Content-Type": "text/event-stream", "Cache-Control": "no-cache", "X-Accel-Buffering": "no",
            "X-Run-Id": rs.run_id if rs else "",
        })
        await resp.prepare(request)
        i = int(request.query.get("from", 0))
        want = request.query.get("run", "")
        # A client resuming a run that is gone (server restart) or was replaced cannot continue by offset: tell it to reload.
        if (want or i) and (not rs or (want and want != rs.run_id) or i > len(rs.events)):
            await resp.write(b"data: " + json.dumps({"type": "resync"}).encode() + b"\n\n")
            return resp
        if not rs:
            await resp.write(b"data: " + json.dumps({"type": "done"}).encode() + b"\n\n")
            return resp
        try:
            while True:
                timed_out = False
                async with rs.cond:
                    if i >= len(rs.events) and not rs.finished:
                        try:
                            await asyncio.wait_for(rs.cond.wait(), 15)
                        except asyncio.TimeoutError:
                            timed_out = True
                    batch = rs.events[i:]
                if batch:
                    for ev in batch:
                        if ev["type"] == "user_message":
                            ev = {**ev, "message": _public_msg(ev["message"])}
                        await resp.write(b"data: " + json.dumps(ev, ensure_ascii=False).encode() + b"\n\n")
                    i += len(batch)
                elif timed_out and not rs.finished:
                    await resp.write(b": keepalive\n\n")
                if rs.finished and i >= len(rs.events):
                    break
        except (ConnectionResetError, asyncio.CancelledError, OSError):
            pass
        return resp

    # ------------------------------------------------------------ uploads / media
    @routes.post("/simple/api/uploads")
    async def upload(request):
        reader = await request.multipart()
        out = []
        async for part in reader:
            if part.name != "file" or not part.filename:
                continue
            data = await part.read(decode=False)
            a = await asyncio.to_thread(store.add_attachment, None, part.filename, data, part.headers.get("Content-Type"))
            out.append({"id": a["id"], "name": a["name"], "kind": a["kind"], "size": a["size"],
                        "url": tools.media_url("att:" + a["id"])})
        return _json(out)

    @routes.get("/simple/api/gallery")
    async def gallery(request):
        import os
        kind = request.query.get("kind", "image")
        exts = {
            "image": {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".avif"},
            "video": {".mp4", ".webm", ".mov", ".mkv", ".avi", ".m4v"},
            "audio": {".mp3", ".wav", ".flac", ".ogg", ".m4a", ".opus", ".aac"},
            "mesh": {".glb", ".gltf", ".obj", ".stl", ".ply", ".fbx", ".usdz"},
        }
        known = set().union(*exts.values())
        root = tools.ops.comfy_dirs()["output"]
        found = []

        def utf8_ok(s: str) -> bool:
            try:
                s.encode("utf-8")
                return True
            except UnicodeEncodeError:
                return False

        def scan():
            for dp, dns, fns in os.walk(root):
                dns[:] = [d for d in dns if not d.startswith(".") and utf8_ok(d)]
                for fn in fns:
                    if not utf8_ok(fn):
                        continue
                    ext = os.path.splitext(fn)[1].lower()
                    if fn.startswith(".") or ext == ".json" and kind != "other":
                        continue
                    ok = ext not in known if kind == "other" else ext in exts.get(kind, ())
                    if ok:
                        fp = os.path.join(dp, fn)
                        try:
                            found.append((os.path.getmtime(fp), os.path.getsize(fp), fp))
                        except OSError:
                            pass
        await asyncio.get_running_loop().run_in_executor(None, scan)
        q = (request.query.get("q") or "").strip().lower()
        if q:
            found = [f for f in found if all(w in os.path.relpath(f[2], root).lower() for w in q.split())]
        age = float(request.query.get("age_days") or 0)
        if age > 0:
            cutoff = time.time() - age * 86400
            found = [f for f in found if f[0] >= cutoff]
        sort = request.query.get("sort") or "new"
        key = {"new": (lambda f: f[0], True), "old": (lambda f: f[0], False), "name": (lambda f: os.path.basename(f[2]).lower(), False),
               "name_desc": (lambda f: os.path.basename(f[2]).lower(), True), "big": (lambda f: f[1], True), "small": (lambda f: f[1], False)}.get(sort)
        found.sort(key=key[0], reverse=key[1]) if key else found.sort(reverse=True)
        out = []
        size_q = int(request.query.get("size") or config.load_settings().get("gallery_page_size") or 25)
        size_q = max(1, min(size_q, 500))
        pages = max(1, -(-len(found) // size_q))
        page = min(max(1, int(request.query.get("page") or 1)), pages)
        for mt, size, fp in found[(page - 1) * size_q: page * size_q]:
            rel = os.path.relpath(fp, root)
            out.append({"kind": {"mesh": "file", "other": "file"}.get(kind, kind), "name": rel, "mtime": mt, "size": size,
                        "url": tools.media_url("output:" + rel.replace(os.sep, "/"))})
        return _json({"items": out, "total": len(found), "page": page, "pages": pages, "size": size_q})

    @routes.get("/simple/api/media")
    async def media(request):
        ref = request.query.get("ref", "")
        if not tools.MEDIA_REF.match(ref) and ref.startswith("/"):
            ref = tools.ref_for_path(ref) or ""   # legacy links stored in old chats used raw paths; only ones inside the allowed folders still resolve
        p = tools.resolve_ref(ref) if tools.MEDIA_REF.match(ref) else None   # never bare names or paths outside the allowed folders
        if not p or not p.is_file() or not tools.is_servable(p):
            return web.Response(status=404, text="not found")
        # Only plain media may be shown inline; everything else (.html, .svg, ...) is a download, so an upload can never run as a page on this origin.
        mime = mimetypes.guess_type(p.name)[0] or ""
        inline = (mime.startswith(("video/", "audio/")) or mime in ("image/png", "image/jpeg", "image/webp", "image/gif", "image/avif", "image/bmp")) and not request.query.get("download")
        fname = urllib.parse.quote(p.name)
        return web.FileResponse(p, headers={"Cache-Control": "private, max-age=3600",
                                            "Content-Disposition": f"{'inline' if inline else 'attachment'}; filename*=UTF-8''{fname}",
                                            "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox; default-src 'none'"})


import asyncio  # noqa: E402  (used inside stream handler)
