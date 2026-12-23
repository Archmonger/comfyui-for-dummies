"""Repro 05: 16-bit grayscale (I;16) PNGs (e.g. ComfyUI depth maps) are clipped to solid white by view_image and image edits."""
import asyncio, base64, io, os, sys, tempfile, types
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


async def main():
    # Create a 16-bit grayscale gradient (0..65535 left-to-right), typical of ComfyUI depth/height maps
    depth = Image.new("I;16", (256, 64))
    for x in range(256):
        val = x * 256  # x=16 -> 4096 (expected ~16 in 8-bit), x=128 -> 32768 (expected ~128 in 8-bit)
        for y in range(64):
            depth.putpixel((x, y), val)
    p = TMP / "output" / "depth16.png"
    depth.save(p)

    # 1. Inspect via media.image_to_b64_info (view_image path)
    _, b64, _, _ = media.image_to_b64_info(p)
    viewed = Image.open(io.BytesIO(base64.b64decode(b64)))
    v_samples = {x: viewed.getpixel((x, 32))[0] for x in (0, 16, 64, 128, 255)}
    print(f"image_to_b64_info samples (expected ~x): {v_samples}")

    # 2. Edit via resize_image (scale=1.0 -> exercises _load_image)
    ctx = tools.ToolContext("c1", {"api_format": "openai"}, lambda p: asyncio.sleep(0))
    r = await tools.REGISTRY["resize_image"].handler(ctx, {"path": "output:depth16.png", "scale": 1.0})
    assert not r.is_error, r.text
    edited = Image.open(r.attach[0]["path"])
    e_samples = {x: edited.getpixel((x, 32))[0] for x in (0, 16, 64, 128, 255)}
    print(f"resize_image(_load_image) samples (expected ~x): {e_samples}")

    # At x=16 (raw 4096/65535 = 6.25% brightness) and x=128 (50% brightness), values should be ~16 and ~128, NOT 255.
    view_ok = abs(v_samples[16] - 16) <= 15 and abs(v_samples[128] - 128) <= 15
    edit_ok = abs(e_samples[16] - 16) <= 15 and abs(e_samples[128] - 128) <= 15
    if view_ok and edit_ok:
        print("PASS: 16-bit grayscale image properly scaled to 8-bit")
        return 0
    print(f"FAIL: 16-bit grayscale PNG was clipped to solid white (x=16 -> {v_samples[16]}/{e_samples[16]}, x=128 -> {v_samples[128]}/{e_samples[128]} instead of ~16 and ~128)!")
    return 1


sys.exit(asyncio.run(main()))
