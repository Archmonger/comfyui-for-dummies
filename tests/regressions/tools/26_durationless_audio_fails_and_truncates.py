"""audio_info returns duration=0.0 for valid audio streams without container duration header (e.g. MediaRecorder WebM/Opus), breaking trim/split/fade and silently truncating mix_audio. Offline; needs ffmpeg/ffprobe."""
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
    ff("-f", "lavfi", "-i", "sine=f=440:d=4:r=44100", str(OUT / "a.wav"))
    # Pipe-written WebM/Opus has no EBML Duration element (identical to browser MediaRecorder recordings).
    with open(OUT / "rec.webm", "wb") as f:
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=f=300:d=9", "-c:a", "libopus", "-f", "webm", "pipe:1"], stdout=f, check=True)

    info = await media.audio_info(OUT / "rec.webm")
    print("audio_info(9s rec.webm) ->", info)
    check(f"audio_info detects real ~9s duration of durationless WebM (got {info['duration']}s)", info["duration"] > 8.5)

    r1 = await call("trim_audio", {"path": "output:rec.webm", "start_seconds": 1, "end_seconds": 3})
    print("trim_audio(rec.webm 1..3s) ->", r1.is_error, r1.text)
    check("trim_audio works on 9s MediaRecorder WebM", not r1.is_error)

    r2 = await call("adjust_audio", {"path": "output:rec.webm", "fade_in_seconds": 1})
    print("adjust_audio(rec.webm fade_in=1) ->", r2.is_error, r2.text)
    check("adjust_audio fade works on 9s MediaRecorder WebM", not r2.is_error)

    # mix_audio defaults to length='longest': mixing 4s WAV + 9s WebM should last ~9s, NOT silently truncate at 4s!
    r3 = await call("mix_audio", {"paths": ["output:a.wav", "output:rec.webm"]})
    print("mix_audio(4s wav + 9s webm) ->", r3.is_error, " | ".join(r3.text.splitlines()[:2]))
    mix_dur = (await media.audio_info(OUT / "edits/a_mix.wav"))["duration"] if (OUT / "edits/a_mix.wav").exists() else 0.0
    check(f"mix_audio(longest) preserves 9s track instead of truncating to 4s (got {mix_dur:.2f}s)", mix_dur > 8.5)

asyncio.run(main())
done()
