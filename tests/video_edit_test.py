"""Offline test of the video editing tools (needs ffmpeg/ffprobe on this machine)."""
import asyncio, os, subprocess, sys, tempfile, types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="dummies-vid-"))
for d in ("input", "output", "temp", "user"):
    (TMP / d).mkdir(parents=True)
fp = types.ModuleType("folder_paths")
fp.get_input_directory = lambda: str(TMP / "input"); fp.get_output_directory = lambda: str(TMP / "output")
fp.get_temp_directory = lambda: str(TMP / "temp"); fp.get_user_directory = lambda: str(TMP / "user"); fp.base_path = str(TMP)
sys.modules["folder_paths"] = fp
os.environ["COMFYUI_DUMMIES_DATA"] = str(TMP / "data")
sys.path.insert(0, str(ROOT))
from PIL import Image
from dummies import media, tools

fails = []
def check(n, ok):
    print(("PASS " if ok else "FAIL ") + n); ok or fails.append(n)

def make(name, frames, fps, size, audio):
    # testsrc2 burns the frame number in, and the red channel ramps so exact frames can be told apart
    cmd = ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"color=c=black:s={size}:r={fps}:d={frames / fps},geq=r='N*2':g=0:b=0"]
    if audio:
        cmd += ["-f", "lavfi", "-i", f"sine=f=440:d={frames / fps}"]
    cmd += ["-frames:v", str(frames), "-c:v", "libx264", "-crf", "10", "-pix_fmt", "yuv420p"] + (["-c:a", "aac", "-shortest"] if audio else [])
    subprocess.run(cmd + [str(TMP / "output" / name)], check=True)

async def main():
    make("a.mp4", 60, 24, "320x240", True)
    make("b.mp4", 30, 30, "640x360", False)
    ctx = tools.ToolContext("c1", {}, lambda p: asyncio.sleep(0))
    call = lambda n, a: tools.REGISTRY[n].handler(ctx, a)
    info = lambda rel: media.video_info(TMP / "output" / rel)

    r = await call("split_video", {"path": "output:a.mp4", "at_frames": [20, 45]})
    check("split ok", not r.is_error and len(r.display) == 3)
    counts = [(await info(f"edits/a_part{i}.mp4"))["frames"] for i in (1, 2, 3)]
    check(f"split frame counts {counts}", counts == [20, 25, 15])
    check("split keeps audio", (await info("edits/a_part2.mp4"))["audio"])
    check("split refs are output refs", all(d["ref"].startswith("output:edits/") for d in r.display))
    check("split rejects out of range", (await call("split_video", {"path": "output:a.mp4", "at_frames": [60]})).is_error)
    check("split needs points", (await call("split_video", {"path": "output:a.mp4"})).is_error)
    r = await call("split_video", {"path": "output:a.mp4", "at_seconds": [1.0], "filename": "sec"})
    check("split by seconds", [(await info(f"edits/sec_part{i}.mp4"))["frames"] for i in (1, 2)] == [24, 36])

    r = await call("trim_video", {"path": "output:a.mp4", "start_frame": 10, "end_frame": 25})
    check("trim count", not r.is_error and (await info("edits/a_trim.mp4"))["frames"] == 15)
    r = await call("trim_video", {"path": "output:a.mp4", "start_frame": 50})
    check("trim open end + no overwrite", (await info("edits/a_trim_2.mp4"))["frames"] == 10)
    check("trim empty range", (await call("trim_video", {"path": "output:a.mp4", "start_frame": 30, "end_frame": 30})).is_error)
    check("trim whole video", (await call("trim_video", {"path": "output:a.mp4"})).is_error)

    r = await call("extract_video_frame", {"path": "output:a.mp4", "frame": 40})
    red = Image.open(TMP / "output/edits/a_frame40.png").convert("RGB").getpixel((5, 5))[0]
    check(f"extract exact frame (red={red}, want ~80)", not r.is_error and abs(red - 80) <= 6 and r.attach)
    r = await call("extract_video_frame", {"path": "output:a.mp4"})
    red = Image.open(TMP / "output/edits/a_frame59.png").convert("RGB").getpixel((5, 5))[0]
    check(f"extract last frame by default (red={red}, want ~118)", abs(red - 118) <= 6)
    check("extract out of range", (await call("extract_video_frame", {"path": "output:a.mp4", "frame": 60})).is_error)
    # the first frame of part 2 must be source frame 20
    await call("extract_video_frame", {"path": "output:edits/a_part2.mp4", "frame": 0})
    red = Image.open(TMP / "output/edits/a_part2_frame0.png").convert("RGB").getpixel((5, 5))[0]
    check(f"split boundary is frame-exact (red={red}, want ~40)", abs(red - 40) <= 6)

    r = await call("join_videos", {"paths": ["output:edits/a_part1.mp4", "output:edits/a_part2.mp4", "output:edits/a_part3.mp4"], "filename": "whole"})
    j = await info("edits/whole.mp4")
    check(f"join restores {j['frames']} frames with audio", not r.is_error and j["frames"] == 60 and j["audio"])
    r = await call("join_videos", {"paths": ["output:a.mp4", "output:b.mp4"]})
    j = await info("edits/a_joined.mp4")
    check(f"join mixed clips -> first clip's size, no audio ({j})", (j["width"], j["height"]) == (320, 240) and not j["audio"] and "dropped" in r.text and "fitted" in r.text
          and abs(j["frames"] - (60 + 24)) <= 1)
    check("join needs two", (await call("join_videos", {"paths": ["output:a.mp4"]})).is_error)
    check("missing file", (await call("trim_video", {"path": "output:nope.mp4", "start_frame": 1})).is_error)
    check("originals untouched", (await info("a.mp4"))["frames"] == 60)
    print("ALL OK" if not fails else f"FAILED: {fails}")
    sys.exit(1 if fails else 0)

asyncio.run(main())
