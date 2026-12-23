"""set_video_audio forces .mp4 container with -c:v copy, failing on VP8 WebM and GIF inputs for both adding audio and muting. Offline; needs ffmpeg/ffprobe."""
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
    ff("-f", "lavfi", "-i", "color=c=blue:s=320x240:r=24:d=2", "-c:v", "libvpx", str(OUT / "vp8.webm"))
    ff("-f", "lavfi", "-i", "color=c=blue:s=320x240:r=24:d=2", "-f", "lavfi", "-i", "sine=f=440:d=2",
       "-c:v", "libvpx", "-c:a", "libopus", "-shortest", str(OUT / "vp8_sound.webm"))
    ff("-f", "lavfi", "-i", "testsrc=s=160x120:r=10:d=2", str(OUT / "anim.gif"))

    r1 = await call("set_video_audio", {"path": "output:vp8.webm", "audio": "output:a.wav"})
    print("set_video_audio(vp8.webm + audio) ->", r1.is_error, r1.text.replace("\n", " | ")[:220])
    check("set_video_audio can add audio to a VP8 .webm video", not r1.is_error)

    r2 = await call("set_video_audio", {"path": "output:vp8_sound.webm"})
    print("set_video_audio(mute vp8_sound.webm) ->", r2.is_error, r2.text.replace("\n", " | ")[:220])
    check("set_video_audio can mute a VP8 .webm video", not r2.is_error)

    r3 = await call("set_video_audio", {"path": "output:anim.gif", "audio": "output:a.wav"})
    print("set_video_audio(anim.gif + audio) ->", r3.is_error, r3.text.replace("\n", " | ")[:220])
    check("set_video_audio can add audio to an animated .gif", not r3.is_error)

asyncio.run(main())
done()
