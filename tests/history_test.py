"""Offline test of list_conversations / search_conversations / get_messages."""
import asyncio, os, sys, tempfile, types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="dummies-hist-"))
for d in ("input", "output", "temp", "user"):
    (TMP / d).mkdir()
fp = types.ModuleType("folder_paths")
fp.get_input_directory = lambda: str(TMP / "input"); fp.get_output_directory = lambda: str(TMP / "output")
fp.get_temp_directory = lambda: str(TMP / "temp"); fp.get_user_directory = lambda: str(TMP / "user"); fp.base_path = str(TMP)
sys.modules["folder_paths"] = fp
os.environ["COMFYUI_DUMMIES_DATA"] = str(TMP / "data")
sys.path.insert(0, str(ROOT))
from dummies import store, tools

fails = []
def check(n, ok):
    print(("PASS " if ok else "FAIL ") + n); ok or fails.append(n)

async def main():
    a = store.create_conversation(); b = store.create_conversation()
    store.rename_conversation(a["id"], "Lighthouse photo"); store.rename_conversation(b["id"], "Mech anime clip")
    store.add_message(a["id"], "user", {"text": "Make a cinematic photo of a lighthouse on a stormy coast", "attachments": []})
    store.add_message(a["id"], "assistant", {"text": "", "tool_calls": [{"id": "1", "name": "run_workflow", "args": {"workflow": "qwen-image", "steps": 20}}]})
    store.add_message(a["id"], "tool", {"tool_call_id": "1", "name": "run_workflow", "text": "Done: lighthouse_00001_.png in 41s"})
    store.add_message(a["id"], "review", {"status": "done"})
    store.add_message(a["id"], "assistant", {"text": "Here is your lighthouse. I used the qwen-image workflow with 20 steps.", "tool_calls": []})
    store.add_message(b["id"], "user", {"text": "Generate a six second anime fight between two mechs", "attachments": []})
    ctx = tools.ToolContext(a["id"], {}, None)
    R = tools.REGISTRY
    r = await R["list_conversations"].handler(ctx, {})
    check("list shows ids, titles and counts", a["id"] in r.text and "Mech anime clip | " in r.text and "4 messages" in r.text and "1 messages" in r.text and "[this chat]" in r.text)
    r = await R["search_conversations"].handler(ctx, {"query": "lighthouse"})
    check("search all finds hits with message numbers", "#1 (user" in r.text and "message #4 (assistant" in r.text and "review" not in r.text.lower().split("match")[0])
    r = await R["search_conversations"].handler(ctx, {"query": "lighthous qwen imagee", "conversation_id": a["id"]})
    check("fuzzy typos still match", "message #" in r.text)
    r = await R["search_conversations"].handler(ctx, {"query": "mechs fight anime"})
    check("other conversation found by words", b["id"] in r.text and a["id"] not in r.text)
    r = await R["search_conversations"].handler(ctx, {"query": "stormy", "chars_before": 10, "chars_after": 10, "conversation_id": a["id"][:6]})
    check("context window + id prefix", "…" in r.text and len(r.text.split("\n")[1]) < 60)
    check("no match", "No matches" in (await R["search_conversations"].handler(ctx, {"query": "zebra unicycle"})).text)
    r = await R["get_messages"].handler(ctx, {"conversation_id": a["id"], "message_num_start": 2, "message_num_end": 3})
    check("get_messages range + numbering", "messages 2-3 of 4" in r.text and "#2 assistant" in r.text and "[tool call] run_workflow" in r.text and "#3 tool" in r.text and "Next: message_num_start=4" in r.text)
    check("get_messages bad id", (await R["get_messages"].handler(ctx, {"conversation_id": "nope"})).is_error)
    check("get_messages past end", (await R["get_messages"].handler(ctx, {"conversation_id": a["id"], "message_num_start": 99})).is_error)
asyncio.run(main())
print("FAILED:", fails) if fails else print("ALL OK")
sys.exit(1 if fails else 0)
