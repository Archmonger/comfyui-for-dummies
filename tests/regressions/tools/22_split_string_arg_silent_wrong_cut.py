"""Passing a string instead of a list for at_frames/at_seconds in split_video/split_audio iterates characters and silently cuts at the wrong positions. Offline; needs ffmpeg/ffprobe."""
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
    ff("-f", "lavfi", "-i", "color=c=black:s=320x240:r=24:d=2.5", "-f", "lavfi", "-i", "sine=f=440:d=2.5",
       "-frames:v", "60", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(OUT / "a.mp4"))

    # Model passes scalar string "48" instead of [48]: iterates '4', '8' and silently splits into 3 parts at frames 4 and 8!
    r = await call("split_video", {"path": "output:a.mp4", "at_frames": "48"})
    print("split_video(at_frames='48') ->", r.is_error, r.text.splitlines()[0])
    check("split_video does not silently split at frames 4 and 8 when given at_frames='48'",
          r.is_error or ("frame(s) 4, 8" not in r.text and len(r.display) == 2))

    # Same in split_audio: at_seconds="12" iterates '1', '2' and silently splits at 1s and 2s!
    r2 = await call("split_audio", {"path": "output:a.mp4", "at_seconds": "12"})
    print("split_audio(at_seconds='12') ->", r2.is_error, r2.text.splitlines()[0])
    check("split_audio does not silently split at 1s and 2s when given at_seconds='12'",
          r2.is_error or "at 1s, 2s" not in r2.text)

asyncio.run(main())
done()
