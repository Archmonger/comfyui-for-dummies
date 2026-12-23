"""Repro 10: media.probe and media.video_info ignore display rotation, causing concat_videos to pillarbox portrait videos and view_video to report swapped dimensions."""
import asyncio, base64, io, os, subprocess, sys, tempfile, types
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

from PIL import Image
from dummies import media, tools


def ff(*args):
    r = subprocess.run(["ffmpeg", "-y", "-v", "error", *args], capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(r.stderr)


async def main():
    out = TMP / "output"
    raw = out / "raw_land.mp4"
    rot = out / "phone_portrait.mp4"
    # Coded 320x180 with display_rotation=90 -> displayed portrait 180x320 (standard smartphone vertical video)
    ff("-f", "lavfi", "-i", "color=c=red:s=320x180:r=24:d=1", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(raw))
    ff("-display_rotation", "90", "-i", str(raw), "-c", "copy", str(rot))

    pr = await media.probe(rot)
    vi = await media.video_info(rot)
    frames = await media.sample_frames(rot, max_frames=1)
    decoded_sz = Image.open(io.BytesIO(base64.b64decode(frames[0][1]))).size

    # concat_videos on two identical portrait clips
    joined = out / "joined.mp4"
    await media.concat_videos([rot, rot], joined, [vi, vi])
    ji = await media.video_info(joined)

    # Check if joined frame has black pillarbox bars at left edge (x=5)
    j_frames = await media.sample_frames(joined, max_frames=1)
    j_im = Image.open(io.BytesIO(base64.b64decode(j_frames[0][1])))
    left_px = j_im.getpixel((5, j_im.height // 2))

    # Also view_video pixel crop using probe's reported width=320, height=180
    ctx = tools.ToolContext("c1", {"api_format": "openai"}, lambda p: asyncio.sleep(0))
    r_crop = await tools.REGISTRY["view_video"].handler(
        ctx, {"path": "output:phone_portrait.mp4", "mode": "frames", "crop": [0, 0, 300, 100]}
    )

    print(f"probe video dims: {pr['video']['width']}x{pr['video']['height']} (actual decoded frame: {decoded_sz[0]}x{decoded_sz[1]})")
    print(f"video_info dims:  {vi['width']}x{vi['height']}")
    print(f"concat_videos([portrait, portrait]) output dims: {ji['width']}x{ji['height']}, left-edge RGB: {left_px} (black bar = pillarboxed!)")
    print(f"view_video crop=[0,0,300,100] (valid for probed 320x180): is_error={r_crop.is_error} | {r_crop.text}")

    ok = (pr["video"]["width"] == 180 and pr["video"]["height"] == 320
          and vi["width"] == 180 and vi["height"] == 320
          and ji["width"] == 180 and ji["height"] == 320)
    if ok:
        print("PASS: display rotation respected in probe, video_info, and concat_videos")
        return 0
    print(f"FAIL: rotated portrait video (180x320) reported as {vi['width']}x{vi['height']} and concat_videos produced pillarboxed {ji['width']}x{ji['height']} landscape output!")
    return 1


sys.exit(asyncio.run(main()))
