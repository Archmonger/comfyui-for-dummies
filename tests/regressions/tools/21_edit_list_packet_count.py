"""video_info counts container packets (nb_read_packets) instead of decoded frames, breaking extract_video_frame (default last frame) and trim_video on stream-copied MP4s with edit lists. Offline; needs ffmpeg/ffprobe."""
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
    # A standard stream-copied clip (ffmpeg -ss <t> -i in.mp4 -c copy out.mp4) has an MP4 edit list with preroll packets
    # that are decoded for reference but not presented: nb_read_packets (168) > actual decoded frames (163).
    ff("-f", "lavfi", "-i", "color=c=black:s=320x240:r=24:d=10,geq=r='mod(N,255)':g=0:b=0",
       "-f", "lavfi", "-i", "sine=f=440:d=10", "-g", "48", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
       str(OUT / "long.mp4"))
    ff("-ss", "3.2", "-i", str(OUT / "long.mp4"), "-c", "copy", str(OUT / "cut.mp4"))

    pr = ffprobe(OUT / "cut.mp4", "stream=nb_read_packets,nb_read_frames", "-count_packets", "-count_frames", "-select_streams", "v:0")["streams"][0]
    info = await media.video_info(OUT / "cut.mp4")
    real_frames = int(pr["nb_read_frames"])
    print(f"cut.mp4: nb_read_packets={pr['nb_read_packets']}, actual nb_read_frames={real_frames}, video_info()['frames']={info['frames']}")
    check(f"video_info reports actual decoded frame count ({real_frames}); got {info['frames']}", info["frames"] == real_frames)

    # Default extract_video_frame (frame=-1, documented primary use case: grab last frame) fails!
    r = await call("extract_video_frame", {"path": "output:cut.mp4"})
    print("extract_video_frame(default last frame) ->", r.is_error, r.text)
    check("extract_video_frame default (last frame) succeeds on stream-copied MP4", not r.is_error)

    # trim_video starting at real_frames passes bounds validation (< 168) and crashes ffmpeg
    r2 = await call("trim_video", {"path": "output:cut.mp4", "start_frame": real_frames})
    print(f"trim_video(start_frame={real_frames}) ->", r2.is_error, r2.text[:200])
    check("trim_video rejects start_frame past last real frame with range error (not ffmpeg EOF crash)",
          r2.is_error and "ffmpeg failed" not in r2.text)

asyncio.run(main())
done()
