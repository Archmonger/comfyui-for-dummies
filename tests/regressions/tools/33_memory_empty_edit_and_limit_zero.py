"""edit_memory accepts blank/empty text and overwrites an existing memory with '', polluting every future system prompt; list_memories(limit=0) misleadingly reports 'No memories.'. Offline."""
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
from dummies import memories

async def main():
    r = await call("add_memory", {"text": "User prefers 16:9 cinematic framing."})
    mid = r.text.split("[")[1].split("]")[0]

    # add_memory rejects whitespace-only text, but edit_memory does not!
    r_add = await call("add_memory", {"text": "   "})
    r_edit = await call("edit_memory", {"id": mid, "text": "   "})
    saved = memories.get(mid)
    print("add_memory('   '):", r_add.is_error, repr(r_add.text))
    print("edit_memory('   '):", r_edit.is_error, repr(r_edit.text), "| stored text:", repr(saved["text"] if saved else None))
    check("edit_memory rejects blank/empty text (consistent with add_memory)", r_edit.is_error)
    check("existing memory was not overwritten with empty string", bool(saved and saved["text"]))

    # Restore non-empty memory and check list_memories(limit=0)
    memories.edit(mid, "User prefers 16:9 cinematic framing.")
    r_lim = await call("list_memories", {"limit": 0})
    print("list_memories(limit=0) with 1 memory saved:", r_lim.is_error, repr(r_lim.text))
    check("list_memories(limit=0) does not falsely claim 'No memories.' when memories exist", r_lim.text != "No memories.")

asyncio.run(main())
done()
