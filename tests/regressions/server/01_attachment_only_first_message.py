import asyncio, os, sys, tempfile, types, json
from pathlib import Path
REPO = str(__import__("pathlib").Path(__file__).resolve().parents[3])
TMP = Path(tempfile.mkdtemp(prefix="dummies-regress-"))
for d in ("input", "output", "temp", "user"):
    (TMP / d).mkdir()
fp = types.ModuleType("folder_paths")
fp.get_input_directory = lambda: str(TMP / "input"); fp.get_output_directory = lambda: str(TMP / "output")
fp.get_temp_directory = lambda: str(TMP / "temp"); fp.get_user_directory = lambda: str(TMP / "user"); fp.base_path = str(TMP)
sys.modules["folder_paths"] = fp
os.environ["COMFYUI_DUMMIES_DATA"] = str(TMP / "data")
sys.path.insert(0, REPO)
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from dummies import agent, config, memories, routes, store, tools
fails = []
def check(n, ok):
    print(("PASS " if ok else "FAIL ") + n); ok or fails.append(n)
def make_app():
    app = web.Application(); r = web.RouteTableDef(); routes.register(r); app.add_routes(r); return app
def finish():
    print("ALL OK" if not fails else f"FAILED: {fails}"); sys.exit(1 if fails else 0)
"""Sending a message that has only an attachment (no text) as the FIRST message of a new chat must start a turn.
The frontend allows it (send() only requires text OR pending attachments)."""
import aiohttp
async def fake_limits(ep): return ep
async def fake_stream(ep, msgs, specs, max_tokens):
    yield {"type": "text", "delta": "nice picture"}
agent.with_limits = fake_limits; agent.stream_completion = fake_stream
agent.reviewer.schedule = lambda *a: None
async def main():
    config.save_settings({"endpoints": [{"id": "e1", "name": "n", "base_url": "http://127.0.0.1:9/v1", "api_key": "k", "model": "m"}],
                          "auto_title": False, "auto_suggestions": False})
    async with TestClient(TestServer(make_app())) as c:
        cid = (await (await c.post("/simple/api/conversations", json={})).json())["id"]
        fd = aiohttp.FormData(); fd.add_field("file", b"\x89PNG fake", filename="cat.png", content_type="image/png")
        att = (await (await c.post("/simple/api/uploads", data=fd)).json())[0]
        r = await c.post(f"/simple/api/conversations/{cid}/messages", json={"text": "", "attachments": [att["id"]], "endpoint_id": "e1"})
        body = await r.text()
        print("POST /messages (attachment only, new chat) ->", r.status, body[:200])
        check("attachment-only first message is accepted (202)", r.status == 202)
        await asyncio.sleep(0.3)
        msgs = store.get_messages(cid)
        print("stored roles:", [m["role"] for m in msgs], "| run registered:", cid in agent.RUNS, "| title:", store.get_conversation(cid)["title"])
        check("a turn was started and the assistant replied", any(m["role"] == "assistant" for m in msgs))
        check("no orphan user message without a run", not (any(m["role"] == "user" for m in msgs) and cid not in agent.RUNS))
        check("chat titled after the attachment", store.get_conversation(cid)["title"] == "cat.png")
asyncio.run(main()); finish()
