"""Offline test of the image editing tools."""
import asyncio, os, sys, tempfile, types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="dummies-img-"))
for d in ("input", "output", "temp", "user"):
    (TMP / d).mkdir(parents=True)
fp = types.ModuleType("folder_paths")
fp.get_input_directory = lambda: str(TMP / "input"); fp.get_output_directory = lambda: str(TMP / "output")
fp.get_temp_directory = lambda: str(TMP / "temp"); fp.get_user_directory = lambda: str(TMP / "user"); fp.base_path = str(TMP)
sys.modules["folder_paths"] = fp
os.environ["COMFYUI_DUMMIES_DATA"] = str(TMP / "data")
sys.path.insert(0, str(ROOT))
from PIL import Image
from dummies import tools

fails = []
def check(n, ok):
    print(("PASS " if ok else "FAIL ") + n); ok or fails.append(n)

OUT = TMP / "output"
R, G, B, Y = (255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0)
def opened(rel): return Image.open(OUT / "edits" / rel)

async def main():
    # 200x100: quadrants red (top-left), green (top-right), blue (bottom-left), yellow (bottom-right)
    im = Image.new("RGB", (200, 100))
    for box, c in (((0, 0, 100, 50), R), ((100, 0, 200, 50), G), ((0, 50, 100, 100), B), ((100, 50, 200, 100), Y)):
        im.paste(c, box)
    im.save(OUT / "q.png")
    Image.new("RGBA", (40, 40), (0, 0, 255, 128)).save(OUT / "t.png")
    Image.new("RGB", (50, 200), R).save(OUT / "tall.jpg", quality=95)
    ctx = tools.ToolContext("c1", {}, lambda p: asyncio.sleep(0))
    call = lambda n, a: tools.REGISTRY[n].handler(ctx, a)

    r = await call("crop_image", {"path": "output:q.png", "box": [0.5, 0, 1, 0.5]})
    o = opened("q_crop.png")
    check("crop fractions -> green quarter", not r.is_error and o.size == (100, 50) and o.getpixel((50, 25)) == G)
    check("crop attaches + displays + output ref", r.attach and r.display[0]["ref"] == "output:edits/q_crop.png")
    r = await call("crop_image", {"path": "output:q.png", "box": [0, 50, 100, 100], "filename": "bl"})
    check("crop pixels -> blue quarter", opened("bl.png").size == (100, 50) and opened("bl.png").getpixel((5, 5)) == B)
    check("crop empty box", (await call("crop_image", {"path": "output:q.png", "box": [0.5, 0.5, 0.5, 1]})).is_error)
    check("crop no overwrite", not (await call("crop_image", {"path": "output:q.png", "box": [0, 0, 0.5, 0.5]})).is_error and opened("q_crop_2.png").getpixel((5, 5)) == R)

    await call("resize_image", {"path": "output:q.png", "width": 100})
    check("resize width keeps proportions", opened("q_resized.png").size == (100, 50))
    await call("resize_image", {"path": "output:q.png", "scale": 2, "filename": "x2"})
    check("resize scale", opened("x2.png").size == (400, 200))
    await call("resize_image", {"path": "output:q.png", "width": 100, "height": 100, "filename": "contain"})
    check("resize contain", opened("contain.png").size == (100, 50))
    await call("resize_image", {"path": "output:q.png", "width": 100, "height": 100, "fit": "cover", "filename": "cover"})
    check("resize cover crops centre", opened("cover.png").size == (100, 100) and opened("cover.png").getpixel((2, 2)) == R and opened("cover.png").getpixel((97, 97)) == Y)
    await call("resize_image", {"path": "output:q.png", "width": 100, "height": 100, "fit": "pad", "pad_color": "#000000", "filename": "pad"})
    check("resize pad letterboxes", opened("pad.png").size == (100, 100) and opened("pad.png").getpixel((50, 2)) == (0, 0, 0))
    await call("resize_image", {"path": "output:q.png", "width": 100, "height": 100, "fit": "stretch", "filename": "st"})
    check("resize stretch", opened("st.png").size == (100, 100) and opened("st.png").getpixel((2, 2)) == R)
    await call("resize_image", {"path": "output:q.png", "width": 110, "multiple_of": 16, "filename": "m16"})
    check("resize multiple_of", opened("m16.png").size == (96, 48))
    check("resize needs a size", (await call("resize_image", {"path": "output:q.png"})).is_error)
    check("resize too big", (await call("resize_image", {"path": "output:q.png", "scale": 500})).is_error)

    await call("rotate_image", {"path": "output:q.png", "degrees": 90})
    o = opened("q_rotated.png")   # clockwise: the left column (red over blue) becomes the top row (blue, red)
    check("rotate 90 clockwise", o.size == (100, 200) and o.getpixel((25, 50)) == B and o.getpixel((75, 50)) == R and o.getpixel((75, 150)) == G)
    await call("rotate_image", {"path": "output:q.png", "flip": "horizontal", "filename": "fh"})
    check("flip horizontal", opened("fh.png").getpixel((5, 5)) == G and opened("fh.png").getpixel((195, 5)) == R)
    await call("rotate_image", {"path": "output:q.png", "flip": "vertical", "filename": "fv"})
    check("flip vertical", opened("fv.png").getpixel((5, 5)) == B)
    await call("rotate_image", {"path": "output:q.png", "degrees": 45, "fill_color": "transparent", "filename": "r45"})
    o = opened("r45.png")
    check("rotate 45 expands with transparent corners", o.mode == "RGBA" and o.size[0] > 200 and o.getpixel((0, 0))[3] == 0)
    check("rotate needs args", (await call("rotate_image", {"path": "output:q.png"})).is_error)

    r = await call("pad_image", {"path": "output:q.png", "left": 10, "bottom": 20, "color": "#000000"})
    o = opened("q_padded.png")
    check("pad sides", o.size == (210, 120) and o.getpixel((2, 2)) == (0, 0, 0) and o.getpixel((12, 2)) == R and o.getpixel((100, 110)) == (0, 0, 0) and "[10, 0, 210, 100]" in r.text)
    await call("pad_image", {"path": "output:q.png", "width": 300, "height": 300, "filename": "sq"})
    o = opened("sq.png")
    check("pad to size centres, default white", o.size == (300, 300) and o.getpixel((1, 1)) == (255, 255, 255) and o.getpixel((52, 102)) == R)
    await call("pad_image", {"path": "output:t.png", "left": 10, "filename": "tp"})
    check("pad keeps transparency", opened("tp.png").mode == "RGBA" and opened("tp.png").getpixel((2, 2))[3] == 0 and opened("tp.png").getpixel((20, 20))[3] == 128)
    check("pad smaller target", (await call("pad_image", {"path": "output:q.png", "width": 50})).is_error)
    check("pad nothing", (await call("pad_image", {"path": "output:q.png"})).is_error)

    r = await call("join_images", {"paths": ["output:q.png", "output:tall.jpg"], "gap": 10, "color": "black"})
    o = opened("q_joined.png")   # tall.jpg 50x200 scaled to height 100 -> 25 wide
    check(f"join horizontal {o.size}", not r.is_error and o.size == (235, 100) and o.getpixel((205, 50)) == (0, 0, 0) and o.getpixel((220, 50))[0] > 240)
    await call("join_images", {"paths": ["output:q.png", "output:q.png"], "direction": "vertical", "filename": "v"})
    check("join vertical", opened("v.png").size == (200, 200) and opened("v.png").getpixel((5, 105)) == R)
    check("join needs two", (await call("join_images", {"paths": ["output:q.png"]})).is_error)

    r = await call("convert_image", {"path": "output:q.png", "format": "jpg", "quality": 80})
    check("convert to jpg", not r.is_error and opened("q.jpg").format == "JPEG" and opened("q.jpg").size == (200, 100))
    await call("convert_image", {"path": "output:t.png", "format": "jpg"})
    px = opened("t.jpg").getpixel((20, 20))
    check(f"convert flattens transparency onto white {px}", opened("t.jpg").mode == "RGB" and px[0] > 110 and px[2] > 240)
    await call("convert_image", {"path": "output:q.png", "format": "webp"})
    check("convert to webp", opened("q.webp").format == "WEBP")
    check("convert bad format", (await call("convert_image", {"path": "output:q.png", "format": "exe"})).is_error)
    await call("crop_image", {"path": "output:tall.jpg", "box": [0, 0, 1, 0.5]})
    check("source format kept (jpg)", opened("tall_crop.jpg").format == "JPEG" and opened("tall_crop.jpg").size == (50, 100))
    await call("crop_image", {"path": "output:q.png", "box": [0, 0, 1, 0.5], "filename": "named.webp"})
    check("filename extension picks format", opened("named.webp").format == "WEBP")
    check("missing file", (await call("crop_image", {"path": "output:nope.png", "box": [0, 0, 1, 1]})).is_error)
    check("original untouched", Image.open(OUT / "q.png").size == (200, 100))
    print("ALL OK" if not fails else f"FAILED: {fails}")
    sys.exit(1 if fails else 0)

asyncio.run(main())
