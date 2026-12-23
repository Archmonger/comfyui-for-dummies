"""adjust_audio forces -ar <source_sample_rate>, so saving as .opus from any 44.1 kHz source always fails with libopus Invalid argument. Offline; needs ffmpeg/ffprobe."""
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
    ff("-f", "lavfi", "-i", "sine=f=440:d=3:r=44100", str(OUT / "a.wav"))
    # Control: trim_audio -> .opus succeeds because it does not force -ar 44100
    r_ctrl = await call("trim_audio", {"path": "output:a.wav", "start_seconds": 1, "filename": "ctrl.opus"})
    print("control trim_audio -> .opus:", r_ctrl.is_error, r_ctrl.text.splitlines()[0])

    # Bug: adjust_audio -> .opus fails because media.adjust_audio appends ["-ar", "44100"] which libopus rejects
    r = await call("adjust_audio", {"path": "output:a.wav", "volume_db": 3, "filename": "louder.opus"})
    print("adjust_audio -> .opus:", r.is_error, r.text.replace("\n", " | "))
    check("adjust_audio succeeds when saving 44.1 kHz audio as .opus", not r.is_error)

asyncio.run(main())
done()
