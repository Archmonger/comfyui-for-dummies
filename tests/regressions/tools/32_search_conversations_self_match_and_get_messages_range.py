"""search_conversations matches its own in-flight tool call in the current chat at score 1.00 (outranking past chats); get_messages returns bogus empty output and wrong Next pointer when message_num_end < message_num_start. Offline."""
import asyncio, json, os, subprocess, sys, tempfile, types, warnings
from pathlib import Path
warnings.simplefilter("ignore")
REPO = str(__import__("pathlib").Path(__file__).resolve().parents[3])
TMP = Path(tempfile.mkdtemp(prefix="dummies-regress-"))
for d in ("input", "output", "temp", "user", "models"):
    (TMP / d).mkdir(parents=True)
fp = types.ModuleType("folder_paths")   # stub of ComfyUI's folder_paths, as tests/video_edit_test.py does
fp.get_input_directory = lambda: str(TMP / "input"); fp.get_output_directory = lambda: str(TMP / "output")
fp.get_temp_directory = lambda: str(TMP / "temp"); fp.get_user_directory = lambda: str(TMP / "user"); fp.base_path = str(TMP)
sys.modules["folder_paths"] = fp
os.environ["COMFYUI_DUMMIES_DATA"] = str(TMP / "data")
sys.path.insert(0, REPO)
from dummies import media, tools, store

fails = []
def check(n, ok):
    print(("PASS " if ok else "FAIL ") + n); ok or fails.append(n)
OUT = TMP / "output"
def ff(*args):
    subprocess.run(["ffmpeg", "-y", "-v", "error", *args], check=True)
def ffprobe(path, entries, *extra):
    r = subprocess.run(["ffprobe", "-v", "error", *extra, "-show_entries", entries, "-of", "json", str(path)], capture_output=True, text=True)
    return json.loads(r.stdout or "{}")
ctx = tools.ToolContext("c1", {}, lambda p: asyncio.sleep(0))
call = lambda n, a: tools.REGISTRY[n].handler(ctx, a)
def done():
    print("ALL OK" if not fails else f"FAILED: {fails}")
    sys.exit(1 if fails else 0)
async def main():
    old = store.create_conversation("Past chat")["id"]
    for i in range(12):
        store.add_message(old, "user" if i % 2 == 0 else "assistant", {"text": f"message {i} discussing purple elephants in workflows"})

    cur = store.create_conversation("Current chat")["id"]
    store.add_message(cur, "user", {"text": "Did we ever talk about that?"})
    # Exactly what agent.py:487 writes to SQLite BEFORE calling _exec_tool at agent.py:499:
    args = {"query": "nonexistent zebra unicorn"}
    store.add_message(cur, "assistant", {"text": "", "reasoning": "", "tool_calls": [{"id": "c1", "name": "search_conversations", "args": args}], "usage": {}})
    ctx_cur = tools.ToolContext(cur, {}, lambda p: asyncio.sleep(0))

    r1 = await tools.REGISTRY["search_conversations"].handler(ctx_cur, args)
    print("1. search for nonexistent query (with in-flight tool_call persisted):")
    print("  ", r1.is_error, repr(r1.text))
    check("search_conversations does not match its own in-flight tool call", "No matches." in r1.text)

    # Even when a real fuzzy match exists in a past chat (score 0.90), the self-match scores 1.00 and takes rank #1!
    args2 = {"query": "purpl elephnt", "max_results": 1}
    store.add_message(cur, "assistant", {"text": "", "reasoning": "", "tool_calls": [{"id": "c2", "name": "search_conversations", "args": args2}], "usage": {}})
    r2 = await tools.REGISTRY["search_conversations"].handler(ctx_cur, args2)
    print("2. fuzzy search with max_results=1 ->", repr(r2.text.splitlines()[0]))
    check("fuzzy search returns the past chat hit instead of its own tool call", old in r2.text and cur not in r2.text)

    # 3. get_messages with end < start (or negative end) returns non-error empty body with bogus range & Next pointer
    r3 = await call("get_messages", {"conversation_id": old, "message_num_start": 8, "message_num_end": 5})
    r4 = await call("get_messages", {"conversation_id": old, "message_num_start": 3, "message_num_end": -1})
    print("3. get_messages(8..5):", r3.is_error, repr(r3.text))
    print("4. get_messages(3..-1):", r4.is_error, repr(r4.text))
    check("get_messages rejects message_num_end < message_num_start as an error", r3.is_error)
    check("get_messages rejects negative message_num_end=-1 as an error", r4.is_error)

asyncio.run(main())
done()
