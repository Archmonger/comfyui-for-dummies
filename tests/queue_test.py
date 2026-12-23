"""Offline test: messages sent mid-run are queued (sent at the end of the turn) or steered (sent after the current step)."""
import asyncio, os, sys, tempfile, types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="dummies-queue-"))
for d in ("input", "output", "temp", "user"):
    (TMP / d).mkdir()
fp = types.ModuleType("folder_paths")
fp.get_input_directory = lambda: str(TMP / "input"); fp.get_output_directory = lambda: str(TMP / "output")
fp.get_temp_directory = lambda: str(TMP / "temp"); fp.get_user_directory = lambda: str(TMP / "user"); fp.base_path = str(TMP)
sys.modules["folder_paths"] = fp
os.environ["COMFYUI_DUMMIES_DATA"] = str(TMP / "data")
sys.path.insert(0, str(ROOT))
from dummies import agent, store, tools

fails = []
def check(n, ok):
    print(("PASS " if ok else "FAIL ") + n); ok or fails.append(n)

EP = {"id": "e", "api_format": "openai_chat", "base_url": "http://x", "model": "m"}
async def limits(ep): return ep
async def prepare(history, ep, cid): return history
async def compact(rs, ep, history, *a): return history
agent.with_limits = limits; agent.prepare = prepare; agent.maybe_compact = compact
agent.reviewer.schedule = lambda *a: None

gate = None          # set to an Event to hold the tool until the test releases it
ran = []
async def slow_tool(ctx, args):
    ran.append(args.get("n"))
    if gate:
        await gate.wait()
    return tools.ToolResult("done")
tools.REGISTRY["t"] = types.SimpleNamespace(handler=slow_tool)
tools.specs = lambda: [{"name": "t", "description": "test tool", "parameters": {}}]

def scripted(rounds):
    """Fake model: each call yields the next scripted round and records what the model was shown."""
    seen = []
    async def stream(ep, msgs, specs, max_tokens):
        seen.append([(m["role"], m.get("text", "")) for m in msgs])
        r = rounds.pop(0)
        for i, n in enumerate(r.get("calls", [])):
            yield {"type": "tool_call", "id": f"c{len(seen)}_{i}", "name": "t", "args": {"n": n}}
        if r.get("text"):
            yield {"type": "text", "delta": r["text"]}
    return stream, seen

def roles(cid):
    return [(m["role"], m.get("text", "")[:9]) for m in store.get_messages(cid) if m["role"] in ("user", "assistant", "tool")]

async def main():
    global gate
    # 1. queued: waits until the model hands back, then runs as a new turn of the same run
    agent.stream_completion, seen = scripted([{"calls": [1]}, {"text": "first"}, {"text": "second"}])
    cid = store.create_conversation()["id"]; gate = asyncio.Event(); ran.clear()
    rs = await agent.start_turn(cid, "one", [], EP); await asyncio.sleep(0.05)
    check("run accepts waiting messages", agent.accepts_queue(cid))
    store.queue_add(cid, "two", [], "queue")
    gate.set(); await rs.task
    check("queued message sent after the turn ended", roles(cid) == [("user", "one"), ("assistant", ""), ("tool", "done"), ("assistant", "first"), ("user", "two"), ("assistant", "second")])
    check("queue drained, run closed", not store.queue_list(cid) and rs.closing and not agent.accepts_queue(cid))
    check("one stream carries both turns", [e["type"] for e in rs.events].count("user_message") == 2 and rs.events[-1]["type"] == "done")

    # 2. steered: goes in right after the current tool call; calls not yet started are answered as skipped
    agent.stream_completion, seen = scripted([{"calls": [1, 2, 3]}, {"text": "ok"}, {"text": "later"}])
    cid = store.create_conversation()["id"]; gate = asyncio.Event(); ran.clear()
    rs = await agent.start_turn(cid, "one", [], EP); await asyncio.sleep(0.05)
    store.queue_add(cid, "wait", [], "queue"); q = store.queue_add(cid, "change", [], "queue")
    store.queue_set_mode(cid, q, "steer")
    gate.set(); await rs.task
    got = roles(cid)
    check("only the running call finished", ran == [1])
    check("steered message jumps ahead, queued one waits", [t for r, t in got if r == "user"] == ["one", "change", "wait"])
    check("skipped calls are answered before the steering message", [r for r, _ in got[:6]] == ["user", "assistant", "tool", "tool", "tool", "user"] and got[3][1].startswith("Not run"))
    check("model sees the steering message in its next round", seen[1][-1] == ("user", "change"))

    # 3. steered while the model is answering without tools: sent as soon as that message completes
    agent.stream_completion, seen = scripted([{"text": "a"}, {"text": "b"}])
    cid = store.create_conversation()["id"]; gate = None
    store.queue_add(cid, "now", [], "steer")
    rs = await agent.start_turn(cid, "one", [], EP); await rs.task
    check("steer after a plain answer", [t for r, t in roles(cid)] == ["one", "a", "now", "b"])

    # 4. a stopped run keeps its waiting messages
    agent.stream_completion, seen = scripted([{"calls": [1]}])
    cid = store.create_conversation()["id"]; gate = asyncio.Event()
    rs = await agent.start_turn(cid, "one", [], EP); await asyncio.sleep(0.05)
    store.queue_add(cid, "kept", [], "queue")
    await agent.cancel(cid)
    check("stop keeps the queue", [x["text"] for x in store.queue_list(cid)] == ["kept"] and not agent.accepts_queue(cid))
    it = store.queue_take(cid, store.queue_list(cid)[0]["id"])
    check("queue_take by id", it["text"] == "kept" and not store.queue_list(cid))
    store.queue_add(cid, "x", [], "queue"); store.delete_conversation(cid)
    check("deleting the chat clears its queue", not store.queue_list(cid))

asyncio.run(main())
print("ALL OK" if not fails else f"FAILED: {fails}")
sys.exit(1 if fails else 0)
