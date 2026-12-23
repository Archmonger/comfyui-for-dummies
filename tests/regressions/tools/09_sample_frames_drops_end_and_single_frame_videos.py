"""Repro 09: sample_frames / view_video drops end timestamps on <=20fps videos and fails completely on single-frame videos."""
import asyncio, os, subprocess, sys, tempfile, types
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="dummies-regress-"))
for d in ("input", "output", "temp", "user"):
    (TMP / d).mkdir(parents=True)
fp = types.ModuleType("folder_paths")
fp.get_input_directory = lambda: str(TMP / "input")
fp.get_output_directory = lambda: str(TMP / "output")
fp.get_temp_directory = lambda: str(TMP / "temp")
fp.get_user_directory = lambda: str(TMP / "user")
fp.base_path = str(TMP)
sys.modules["folder_paths"] = fp
os.environ["COMFYUI_DUMMIES_DATA"] = str(TMP / "data")
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[3]))

from dummies import tools, media


def ff(*args):
    r = subprocess.run(["ffmpeg", "-y", "-v", "error", *args], capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(r.stderr)


async def main():
    out = TMP / "output"
    # 1. 2.0s 16fps clip (32 frames; standard Wan 2.1/2.2 ComfyUI video framerate, last frame PTS = 1.9375s)
    v16 = out / "wan_16fps.mp4"
    ff("-f", "lavfi", "-i", "color=c=blue:s=160x120:r=16:d=2", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(v16))

    # 2. Single-frame 16fps clip (1 frame, PTS = 0.000s, dur = 0.0625s)
    v1f = out / "one_frame.mp4"
    ff("-f", "lavfi", "-i", "color=c=green:s=160x120:r=16", "-frames:v", "1", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(v1f))

    ctx = tools.ToolContext("c1", {"api_format": "openai"}, lambda p: asyncio.sleep(0))

    r_end = await tools.REGISTRY["view_video"].handler(ctx, {"path": "output:wan_16fps.mp4", "mode": "frames", "at": [2.0]})
    r_multi = await tools.REGISTRY["view_video"].handler(ctx, {"path": "output:wan_16fps.mp4", "mode": "frames", "at": [0.0, 1.0, 2.0]})
    r_one = await tools.REGISTRY["view_video"].handler(ctx, {"path": "output:one_frame.mp4", "mode": "frames"})

    print(f"16fps view_video(at=[2.0]): is_error={r_end.is_error} | {r_end.text}")
    print(f"16fps view_video(at=[0,1,2]): is_error={r_multi.is_error}, frames={len(r_multi.attach)} | {r_multi.text.splitlines()[-1]}")
    print(f"1-frame view_video(default): is_error={r_one.is_error} | {r_one.text}")

    fails = []
    if r_end.is_error or len(r_end.attach) != 1:
        fails.append("at=[2.0] on 2.0s 16fps video extracted 0 frames")
    if r_multi.is_error or len(r_multi.attach) != 3:
        fails.append(f"at=[0.0, 1.0, 2.0] silently dropped the end frame (got {len(r_multi.attach)}/3)")
    if r_one.is_error or len(r_one.attach) < 1:
        fails.append("default view_video on 1-frame video extracted 0 frames")

    if not fails:
        print("PASS: all valid frames extracted")
        return 0
    for f in fails:
        print(f"FAIL: {f}")
    return 1


sys.exit(asyncio.run(main()))
