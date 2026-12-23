"""Repro 11: sample_frames / view_video passes unclamped/unsorted crop boxes to ffmpeg, failing with misleading timestamp error or silently returning a 2x2 sliver."""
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
from dummies import tools, media


def ff(*args):
    r = subprocess.run(["ffmpeg", "-y", "-v", "error", *args], capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(r.stderr)


async def main():
    out = TMP / "output"
    vid = out / "clip.mp4"
    ff("-f", "lavfi", "-i", "color=c=blue:s=320x180:r=24:d=2", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(vid))
    img = out / "clip.png"
    Image.new("RGB", (320, 180), (0, 0, 255)).save(img)

    ctx = tools.ToolContext("c1", {"api_format": "openai"}, lambda p: asyncio.sleep(0))

    # 1. Slightly overshooting pixel box [0, 0, 400, 180] on 320x180:
    # view_image clamps it and succeeds; view_video fails and blames timestamps!
    r_img = await tools.REGISTRY["view_image"].handler(ctx, {"path": "output:clip.png", "crop": [0, 0, 400, 180]})
    r_vid = await tools.REGISTRY["view_video"].handler(ctx, {"path": "output:clip.mp4", "mode": "frames", "max_frames": 1, "crop": [0, 0, 400, 180]})
    print(f"view_image crop=[0,0,400,180]: is_error={r_img.is_error} | {r_img.text}")
    print(f"view_video crop=[0,0,400,180]: is_error={r_vid.is_error} | {r_vid.text}")

    # 2. Swapped fraction box [0.8, 0.8, 0.2, 0.2]:
    # view_image sorts it -> 192x108; sample_frames clamps width/height to 0.01 -> tiny 2x2 sliver!
    _, _, _, img_sent = media.image_to_b64_info(img, crop=[0.8, 0.8, 0.2, 0.2])
    fr_swap = await media.sample_frames(vid, max_frames=1, crop=[0.8, 0.8, 0.2, 0.2])
    vid_swap_sz = Image.open(io.BytesIO(base64.b64decode(fr_swap[0][1]))).size if fr_swap else None
    print(f"swapped [0.8,0.8,0.2,0.2]: image_to_b64_info sent={img_sent}, sample_frames sent={vid_swap_sz}")

    fails = []
    if r_vid.is_error and "requested times" in r_vid.text:
        fails.append("out-of-bounds pixel crop failed with misleading timestamp error instead of clamping or reporting crop bounds")
    if vid_swap_sz and (vid_swap_sz[0] < 50 or vid_swap_sz[1] < 50):
        fails.append(f"swapped fraction crop [0.8,0.8,0.2,0.2] silently produced a {vid_swap_sz} sliver instead of sorting (expected {img_sent}) or rejecting")
    if not fails:
        print("PASS: video crop clamping and ordering match image_to_b64_info")
        return 0
    for f in fails:
        print(f"FAIL: {f}")
    return 1


sys.exit(asyncio.run(main()))
