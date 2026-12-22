"""Offline test of forking a conversation at a message."""
import os, sys, tempfile, types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="dummies-fork-"))
for d in ("input", "output", "temp", "user"):
    (TMP / d).mkdir()
fp = types.ModuleType("folder_paths")
fp.get_input_directory = lambda: str(TMP / "input"); fp.get_output_directory = lambda: str(TMP / "output")
fp.get_temp_directory = lambda: str(TMP / "temp"); fp.get_user_directory = lambda: str(TMP / "user"); fp.base_path = str(TMP)
sys.modules["folder_paths"] = fp
os.environ["COMFYUI_DUMMIES_DATA"] = str(TMP / "data")
sys.path.insert(0, str(ROOT))
from dummies import store

fails = []
def check(n, ok):
    print(("PASS " if ok else "FAIL ") + n); ok or fails.append(n)

a = store.create_conversation(endpoint_id="ep1"); cid = a["id"]
att = store.add_attachment(cid, "cat.png", b"PNGDATA", "image/png")
u1 = store.add_message(cid, "user", {"text": "first", "attachments": [{k: att[k] for k in ("id", "name", "kind", "mime", "path", "comfy_name")}]})
a1 = store.add_message(cid, "assistant", {"text": "reply one", "tool_calls": []})
s1 = store.add_message(cid, "summary", {"text": "sum", "upto": a1})
u2 = store.add_message(cid, "user", {"text": "second", "attachments": []})
a2 = store.add_message(cid, "assistant", {"text": "reply two", "tool_calls": []})
store.set_sys(cid, s1, "SYSTEM"); store.set_mem_seen(cid, {"m": {"text": "x"}})
other = store.create_conversation(); store.add_message(other["id"], "user", {"text": "noise", "attachments": []})

f = store.fork_conversation(cid, u2, "T (fork)")
fm = store.get_messages(f["id"])
check("fork keeps messages up to the fork point", [m["text"] for m in fm] == ["first", "reply one", "sum", "second"])
check("title and model carried", f["title"] == "T (fork)" and f["endpoint_id"] == "ep1")
check("new message ids", not {m["id"] for m in fm} & {u1, a1, s1, u2, a2})
check("summary pointer remapped", fm[2]["upto"] == fm[1]["id"])
sysrow = store.get_sys(f["id"])
check("frozen system prompt carried and remapped", sysrow == {"summary_id": fm[2]["id"], "system": "SYSTEM"})
check("memory snapshot carried", store.get_mem_seen(f["id"]) == {"m": {"text": "x"}})
fa = fm[0]["attachments"][0]
check("attachment duplicated", fa["id"] != att["id"] and Path(fa["path"]).read_bytes() == b"PNGDATA" and store.get_attachment(fa["id"])["conv_id"] == f["id"])
check("source untouched", [m["id"] for m in store.get_messages(cid)] == [u1, a1, s1, u2, a2])

early = store.fork_conversation(cid, a1, "early")
check("fork before the summary drops the stale system prompt", store.get_sys(early["id"]) is None and len(store.get_messages(early["id"])) == 2)

store.delete_conversation(cid)
check("fork survives deleting the source", Path(fa["path"]).exists() and len(store.get_messages(f["id"])) == 4)
store.delete_conversation(f["id"])
check("deleting the fork removes its copy", not Path(fa["path"]).exists())
print("ALL OK" if not fails else f"FAILED: {fails}")
sys.exit(1 if fails else 0)
