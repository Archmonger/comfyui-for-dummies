"""Repro 04: media.image_to_b64_info drops alpha channel on grayscale+alpha (LA) PNGs due to operator precedence bug."""
import base64, io, sys, tempfile
from pathlib import Path

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[3]))

from PIL import Image
from dummies import media

TMP = Path(tempfile.mkdtemp(prefix="dummies-regress-"))
la_path = TMP / "mask_la.png"
im = Image.new("LA", (64, 64), (255, 0))  # transparent white
im.paste((255, 255), (16, 16, 48, 48))    # opaque white center
im.save(la_path, "PNG")

mime, b64, orig, sent = media.image_to_b64_info(la_path)
decoded = Image.open(io.BytesIO(base64.b64decode(b64)))
print(f"input mode: {Image.open(la_path).mode}, info keys: {list(Image.open(la_path).info.keys())}")
print(f"image_to_b64_info -> mime={mime}, decoded.mode={decoded.mode}, corner_pixel={decoded.getpixel((2, 2))}")

if mime == "image/png" and decoded.mode == "RGBA" and decoded.getpixel((2, 2))[3] == 0:
    print("PASS: LA PNG preserved transparency as RGBA PNG")
    sys.exit(0)
print(f"FAIL: LA PNG transparency was dropped (encoded as {mime}, mode={decoded.mode} instead of lossless RGBA image/png)!")
sys.exit(1)
