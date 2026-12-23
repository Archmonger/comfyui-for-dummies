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
"""Fork at an early message: the frozen system prompt (with the OLD memory list) and the 'memories already seen' snapshot are
copied, but the [Updated Memories] note that lived after the fork point is dropped -> the forked chat's model is never told
about the newer memory. (The edit-and-resend path handles exactly this by clearing the frozen prompt; fork does not.)"""
seen = []
async def fake_limits(ep): return ep
async def fake_stream(ep, msgs, specs, max_tokens):
    seen.append(json.dumps(msgs, ensure_ascii=False, default=str))
    yield {"type": "text", "delta": "ok"}
agent.with_limits = fake_limits; agent.stream_completion = fake_stream
agent.reviewer.schedule = lambda *a: None
agent.hardware.prompt_block = lambda: ""
async def wait(cid):
    rs = agent.RUNS[cid]; await rs.task
async def main():
    config.save_settings({"endpoints": [{"id": "e1", "name": "n", "base_url": "http://127.0.0.1:9/v1", "api_key": "k", "model": "m"}],
                          "auto_title": False, "auto_suggestions": False, "auto_review_memories": False})
    memories.add("MEMORY-A user likes cats")
    async with TestClient(TestServer(make_app())) as c:
        cid = (await (await c.post("/simple/api/conversations", json={})).json())["id"]
        post = lambda cid, t: c.post(f"/simple/api/conversations/{cid}/messages", json={"text": t, "attachments": [], "endpoint_id": "e1"})
        await post(cid, "first"); await wait(cid)
        memories.add("MEMORY-B always use 16:9")          # user adds a memory in Settings between turns
        await post(cid, "second"); await wait(cid)
        check("sanity: source chat's model is told about MEMORY-B", "MEMORY-B" in seen[-1])
        msgs = store.get_messages(cid)
        print("source roles:", [m["role"] for m in msgs])
        u1 = next(m["id"] for m in msgs if m["role"] == "user")
        f = await (await c.post(f"/simple/api/conversations/{cid}/fork", json={"message_id": u1, "whole_turn": True})).json()
        print("fork roles:", [m["role"] for m in store.get_messages(f["id"])])
        await post(f["id"], "third"); await wait(f["id"])
        sent = seen[-1]
        print("fork request mentions MEMORY-A:", "MEMORY-A" in sent, "| mentions MEMORY-B:", "MEMORY-B" in sent)
        check("forked chat's model is told about MEMORY-B (current memory)", "MEMORY-B" in sent)
asyncio.run(main()); finish()
