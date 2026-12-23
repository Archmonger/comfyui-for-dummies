"""Variable-frame-rate video: the *_seconds arguments of trim_video / extract_video_frame land on the wrong frames, and split_video cuts the audio at the wrong time (A/V desync). Offline; needs ffmpeg/ffprobe."""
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
from PIL import Image

def red(path):   # the source burns the frame index into the red channel
    return Image.open(path).convert("RGB").getpixel((5, 5))[0]

async def main():
    # 144 frames: frames 0-23 shown at 4 fps (t = 0 .. 5.75 s), frames 24-143 at 30 fps (t = 6 .. 9.97 s); 10 s of audio.
    # (Screen recordings, phone clips and GIFs with uneven delays are variable-frame-rate like this.)
    ff("-f", "lavfi", "-i", "color=c=black:s=320x240:r=30:d=4.8,geq=r='N':g=0:b=0", "-f", "lavfi", "-i", "sine=f=440:d=10",
       "-vf", "setpts='if(lt(N,24),N*0.25,6+(N-24)/30)/TB'", "-fps_mode", "vfr", "-frames:v", "144",
       "-c:v", "libx264", "-crf", "10", "-pix_fmt", "yuv420p", "-c:a", "aac", "-t", "10", str(OUT / "vfr.mp4"))
    pk = ffprobe(OUT / "vfr.mp4", "packet=pts_time", "-select_streams", "v:0")["packets"]
    pts = sorted(float(p["pts_time"]) for p in pk)
    print(f"source: {len(pts)} frames; frame 12 is shown at t={pts[12]}s, frame 24 at t={pts[24]}s, last at t={pts[-1]}s")
    print("video_info:", await media.video_info(OUT / "vfr.mp4"))

    r = await call("extract_video_frame", {"path": "output:vfr.mp4", "seconds": 3, "filename": "at3s"})
    print("extract_video_frame(seconds=3) ->", r.text.splitlines()[0])
    got = red(OUT / "edits/at3s.png")
    check(f"extract_video_frame(seconds=3) returns the frame shown at t=3s (frame 12); got frame ~{got} (shown at t={pts[min(got, 143)]:.2f}s)", abs(got - 12) <= 4)

    r = await call("trim_video", {"path": "output:vfr.mp4", "start_seconds": 3, "end_seconds": 5})
    print("trim_video(start_seconds=3, end_seconds=5) ->", r.text.splitlines()[0])
    await call("extract_video_frame", {"path": "output:edits/vfr_trim.mp4", "frame": 0, "filename": "trim_first"})
    first = red(OUT / "edits/trim_first.png")
    dur = float(ffprobe(OUT / "edits/vfr_trim.mp4", "stream=duration", "-select_streams", "v:0")["streams"][0]["duration"])
    check(f"trim 3s-5s starts at the frame shown at t=3s (frame 12); got frame ~{first} (shown at t={pts[min(first, 143)]:.2f}s)", abs(first - 12) <= 4)
    check(f"trim 3s-5s keeps 2 seconds of video; got {dur:.2f}s", abs(dur - 2.0) <= 0.3)

    r = await call("split_video", {"path": "output:vfr.mp4", "at_frames": [24]})
    print("split_video(at_frames=[24]) ->", " | ".join(r.text.splitlines()[:3]))
    for k, want in ((1, 6.0), (2, 4.0)):
        st = {s["codec_type"]: float(s["duration"]) for s in ffprobe(OUT / f"edits/vfr_part{k}.mp4", "stream=codec_type,duration")["streams"]}
        check(f"part {k}: audio covers the same {want:.0f}s as its video (video {st['video']:.2f}s, audio {st['audio']:.2f}s)", abs(st["audio"] - st["video"]) <= 0.25)

asyncio.run(main())
done()
