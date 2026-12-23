"""Repro 03: view_image ignores EXIF orientation while crop_image applies exif_transpose, causing coordinate/region mismatch."""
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


def make_exif_rotated_jpeg(path: Path) -> None:
    """200x100 raw quadrants (TL=Red, TR=Green, BL=Blue, BR=Yellow) with EXIF Orientation=6 (90° CW -> 100x200 portrait, TL=Blue)."""
    im = Image.new("RGB", (200, 100))
    im.paste((255, 0, 0), (0, 0, 100, 50))      # raw top-left: RED
    im.paste((0, 255, 0), (100, 0, 200, 50))    # raw top-right: GREEN
    im.paste((0, 0, 255), (0, 50, 100, 100))    # raw bottom-left: BLUE
    im.paste((255, 255, 0), (100, 50, 200, 100))  # raw bottom-right: YELLOW
    exif = im.getexif()
    exif[274] = 6  # Orientation: Rotate 90 CW
    im.save(path, "JPEG", quality=100, subsampling=0, exif=exif.tobytes())


async def main():
    img_path = TMP / "output" / "phone.jpg"
    make_exif_rotated_jpeg(img_path)
    ctx = tools.ToolContext("c1", {"api_format": "openai"}, lambda p: asyncio.sleep(0))

    # 1. Model inspects image via view_image
    r_view = await tools.REGISTRY["view_image"].handler(ctx, {"path": "output:phone.jpg"})
    assert not r_view.is_error, r_view.text
    att = r_view.attach[0]
    _, b64 = media.image_to_b64(att["path"], att["max_edge"], att["quality"])
    seen_im = Image.open(io.BytesIO(base64.b64decode(b64)))
    seen_tl = seen_im.getpixel((10, 10))
    print(f"view_image text: {r_view.text}")
    print(f"view_image sent size: {seen_im.size}, top-left RGB: {seen_tl}")

    # 2. Model crops the top-left quadrant [0, 0, 0.5, 0.5] based on what view_image showed
    r_crop = await tools.REGISTRY["crop_image"].handler(ctx, {"path": "output:phone.jpg", "box": [0, 0, 0.5, 0.5]})
    assert not r_crop.is_error, r_crop.text
    cropped_im = Image.open(r_crop.attach[0]["path"])
    cropped_tl = cropped_im.getpixel((10, 10))
    print(f"crop_image text: {r_crop.text.splitlines()[0]}")
    print(f"crop_image output size: {cropped_im.size}, top-left RGB: {cropped_tl}")

    # 3. Also test pixel crop valid for view_image's reported 200x100 right half [120, 0, 200, 100]
    r_px = await tools.REGISTRY["crop_image"].handler(ctx, {"path": "output:phone.jpg", "box": [120, 0, 200, 100]})
    print(f"crop_image pixel box [120,0,200,100]: is_error={r_px.is_error} | {r_px.text.splitlines()[0]}")

    # Expected: view_image sees the EXIF-transposed 100x200 image matching crop_image (same top-left color).
    same_size = seen_im.size == (100, 200)
    same_color = all(abs(a - b) < 30 for a, b in zip(seen_tl, cropped_tl))
    if same_size and same_color:
        print("PASS: view_image and crop_image agree on EXIF orientation")
        return 0
    print(f"FAIL: view_image showed unrotated {seen_im.size} (TL={seen_tl}, red), while crop_image operated on EXIF-rotated 100x200 (cropped TL={cropped_tl}, blue) and rejected view_image's pixel coordinates!")
    return 1


sys.exit(asyncio.run(main()))
