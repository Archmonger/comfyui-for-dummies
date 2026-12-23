"""Failed or cancelled ffmpeg edits leave partial/corrupt files behind in output/edits/ (unlike huggingface_download). Offline; needs ffmpeg/ffprobe."""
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
    # 1. User cancels a long trim_video mid-encode (Stop button -> CancelledError)
    ff("-f", "lavfi", "-i", "testsrc2=s=1280x720:r=30:d=30", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(OUT / "big.mp4"))
    t = asyncio.create_task(call("trim_video", {"path": "output:big.mp4", "start_frame": 5}))
    await asyncio.sleep(1.2)
    t.cancel()
    try:
        await t
    except asyncio.CancelledError:
        pass
    await asyncio.sleep(0.2)
    left_cancel = sorted((p.name, p.stat().st_size) for p in (OUT / "edits").iterdir())
    print("after CancelledError, output/edits contains:", left_cancel)
    check(f"cancelled trim_video leaves no partial/corrupt file in output/edits (found {left_cancel})", not left_cancel)

    # 2. A failed ffmpeg command (here: Opus cannot be encoded at 44.1 kHz) leaves a 0-byte file where the result should be
    leaked = OUT / "edits/fail_out.opus"
    try:
        await media._ffmpeg("-f", "lavfi", "-i", "sine=f=440:d=2:r=44100", "-c:a", "libopus", "-ar", "44100", str(leaked))
        print("ffmpeg unexpectedly succeeded")
    except RuntimeError as e:
        print("failed ffmpeg ->", str(e)[:140].replace("\n", " "))
    check(f"failed ffmpeg leaves no 0-byte file at {leaked.name} (exists={leaked.exists()}, size={leaked.stat().st_size if leaked.exists() else 'n/a'})",
          not leaked.exists())

asyncio.run(main())
done()
