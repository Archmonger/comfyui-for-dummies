"""split_audio and convert_audio apply Path(...).stem twice instead of _stem(), silently stripping version dots from ComfyUI filenames like ace-step-v1.5_00001_.flac (unlike trim_audio / split_video). Offline; needs ffmpeg/ffprobe."""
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
    ff("-f", "lavfi", "-i", "sine=f=440:d=4:r=44100", str(OUT / "ace-step-v1.5_00001_.flac"))

    r_trim = await call("trim_audio", {"path": "output:ace-step-v1.5_00001_.flac", "start_seconds": 1})
    r_split = await call("split_audio", {"path": "output:ace-step-v1.5_00001_.flac", "at_seconds": [2]})
    r_conv = await call("convert_audio", {"path": "output:ace-step-v1.5_00001_.flac", "format": "mp3"})

    trim_names = [d["name"] for d in r_trim.display]
    split_names = [d["name"] for d in r_split.display]
    conv_names = [d["name"] for d in r_conv.display]
    print("trim_audio (control):", trim_names)
    print("split_audio:", split_names)
    print("convert_audio:", conv_names)
    check(f"split_audio keeps full stem 'ace-step-v1.5_00001_' (got {split_names})", split_names == ["ace-step-v1.5_00001__part1.flac", "ace-step-v1.5_00001__part2.flac"])
    check(f"convert_audio keeps full stem 'ace-step-v1.5_00001_' (got {conv_names})", conv_names == ["ace-step-v1.5_00001_.mp3"])

asyncio.run(main())
done()
