"""Offline regression tests for the bugs fixed in the December code review."""
import asyncio, os, sys, tempfile, types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="dummies-review-"))
for d in ("input", "output", "temp", "user"):
    (TMP / d).mkdir()
fp = types.ModuleType("folder_paths")
fp.get_input_directory = lambda: str(TMP / "input"); fp.get_output_directory = lambda: str(TMP / "output")
fp.get_temp_directory = lambda: str(TMP / "temp"); fp.get_user_directory = lambda: str(TMP / "user"); fp.base_path = str(TMP)
sys.modules["folder_paths"] = fp
os.environ["COMFYUI_DUMMIES_DATA"] = str(TMP / "data")
sys.path.insert(0, str(ROOT))
from dummies import agent, comfy_ops, config, hardware, llm, memories, store, tools

fails = []
def check(n, ok):
    print(("PASS " if ok else "FAIL ") + n); ok or fails.append(n)

# ---- model adapters
img = {"type": "image", "mime": "image/png", "b64": "AAA"}
ms = [{"role": "user", "parts": [{"type": "text", "text": "hi"}]},
      {"role": "assistant", "text": "", "tool_calls": [{"id": "a", "name": "v", "args": {}}, {"id": "b", "name": "v", "args": {}}],
       "thinking": [{"type": "thinking", "thinking": "t", "signature": "sig"}]},
      {"role": "tool", "id": "a", "name": "v", "text": "ok", "parts": [img]}, {"role": "tool", "id": "b", "name": "v", "text": "ok", "parts": [img]}]
check("chat: tool results stay together, media follows the group", [m["role"] for m in llm._chat_messages(ms)] == ["user", "assistant", "tool", "tool", "user"])
_, am = llm._anthropic_messages(ms)
check("anthropic: thinking block leads the tool_use turn", [b["type"] for b in am[1]["content"]] == ["thinking", "tool_use", "tool_use"])
check("request url/auth per format", llm._request({"api_format": "anthropic", "base_url": "http://x", "api_key": "k"}, "messages")[0] == "http://x/v1/messages"
      and llm._request({"api_format": "openai_chat", "base_url": "http://x/v1", "api_key": "k"}, "models")[1]["Authorization"] == "Bearer k")

# ---- memories: ids with brackets
m = memories.add("likes blue")
check("edit_memory accepts [id]", memories.edit(f"[{m['id']}]", "likes green") and memories.get(m["id"])["text"] == "likes green")
check("remove_memory accepts [id]", memories.remove(f" [{m['id']}] ") and memories.get(m["id"]) is None)

# ---- store
c = store.create_conversation(); cid = c["id"]
store.add_message(cid, "user", {"text": "a", "attachments": []}); store.add_message(cid, "tool", {"text": "x"}); last = store.add_message(cid, "assistant", {"text": "b"})
check("count_messages", store.count_messages(cid, ("user", "assistant")) == 2)
store.set_sys(cid, 0, "SYS"); store.clear_sys(cid)
check("clear_sys", store.get_sys(cid) is None)
before = len(store.list_conversations())
orig = store._fork_into
store._fork_into = lambda *a: (_ for _ in ()).throw(RuntimeError("disk full"))
try:
    store.fork_conversation(cid, last, "x"); raised = False
except RuntimeError:
    raised = True
store._fork_into = orig
check("failed fork leaves no half-copied chat", raised and len(store.list_conversations()) == before)

# ---- tools
check("names with dots keep their stem", tools._stem("wan2.2_00001__trim") == "wan2.2_00001__trim" and tools._stem("clip.v2.mp4") == "clip.v2")
check("edit destination keeps dotted names", tools._edit_dest("wan2.2_00001__trim").name == "wan2.2_00001__trim.mp4")
check("frames folder is servable", tools.ref_for_path(tools.scratch_dir("frames") / "x.jpg") == "data:frames/x.jpg")
(TMP / "output" / "big.txt").write_text("x" * 100000); (TMP / "output" / "bin.dat").write_bytes(b"\x00\x01" * 10)
async def _noop(_p): return None
ctx = tools.ToolContext(cid, {"api_format": "openai_chat"}, _noop)
r = asyncio.run(tools.REGISTRY["read_file"].handler(ctx, {"path": "output:big.txt", "offset": -5, "limit": 10 ** 9}))
check("read_file clamps offset and limit", not r.is_error and len(r.text) < 4 * tools.MAX_TEXT + 200 and "offset=" in r.text)
check("read_file refuses binary", asyncio.run(tools.REGISTRY["read_file"].handler(ctx, {"path": "output:bin.dat"})).is_error)

# ---- graph validation never crashes on malformed graphs
info = {"A": {"input": {"required": {"x": ["INT", {}]}}, "output": ["INT"]}}
p = comfy_ops.validate_graph({"1": {"class_type": "A", "inputs": [1, 2]}, "2": {"class_type": "A", "inputs": {"x": ["3", 0]}}, "3": "junk"}, info)
check("validate_graph reports malformed nodes", any("'inputs' must be an object" in s for s in p) and any("missing" in s for s in p))

# ---- hardware probe tolerates odd monitor data
mod = types.ModuleType("fake_monitor"); mod.__file__ = "/x/custom_nodes/fake/__init__.py"; mod.stats = {0: {}, "last_update": "yesterday", "vram_total": 8, "vram_used": 1}
sys.modules["fake_monitor"] = mod
check("monitor_pools survives non-string keys", hardware.monitor_pools()[1] == [("vram", 8.0, 1.0)])
del sys.modules["fake_monitor"]

# ---- agent: Stop during setup must not leave the chat "running"; hidden tools cannot be called
async def agent_checks():
    async def slow(ep): await asyncio.sleep(30)
    agent.with_limits = slow
    ep = {"id": "e", "api_format": "openai_chat", "base_url": "http://127.0.0.1:9", "model": "m"}
    c2 = store.create_conversation(); await agent.start_turn(c2["id"], "hello", [], ep)
    await asyncio.sleep(0.05)
    check("run registered", agent.is_running(c2["id"]))
    await agent.cancel(c2["id"])
    check("stop during setup ends the run", not agent.is_running(c2["id"]) and agent.RUNS[c2["id"]].events[-1]["type"] == "done")
    c3 = store.create_conversation(); await agent.start_turn(c3["id"], "hello", [], ep); await asyncio.sleep(0.05)
    await agent.cancel(c3["id"]); store.delete_conversation(c3["id"]); agent.forget(c3["id"])
    check("deleted chat leaves no run state", c3["id"] not in agent.RUNS)
    config.save_settings({**config.load_settings(), "memories_enabled": False})
    rs = agent.RunState(c2["id"])
    await agent._exec_tool(rs, ep, {"id": "t1", "name": "add_memory", "args": {"text": "sneaky"}})
    check("hidden tool is not executed", not any(x["text"] == "sneaky" for x in memories.list_memories()))
asyncio.run(agent_checks())

print("ALL OK" if not fails else f"FAILED: {fails}")
sys.exit(1 if fails else 0)
