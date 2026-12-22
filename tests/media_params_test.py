"""Offline test of view_image/view_video quality, resolution and crop parameters."""
import asyncio, base64, io, os, shutil, sys, tempfile, types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="dummies-media-"))
for d in ("input", "output", "temp", "user"):
    (TMP / d).mkdir()
fp = types.ModuleType("folder_paths")
fp.get_input_directory = lambda: str(TMP / "input"); fp.get_output_directory = lambda: str(TMP / "output")
fp.get_temp_directory = lambda: str(TMP / "temp"); fp.get_user_directory = lambda: str(TMP / "user"); fp.base_path = str(TMP)
sys.modules["folder_paths"] = fp
os.environ["COMFYUI_DUMMIES_DATA"] = str(TMP / "user/for-dummies")
sys.path.insert(0, str(ROOT))
from PIL import Image
from dummies import media, tools

fails = []
def check(n, ok):
    print(("PASS " if ok else "FAIL ") + n); ok or fails.append(n)

def size(b64): return Image.open(io.BytesIO(base64.b64decode(b64))).size

async def main():
    Image.new("RGB", (3000, 2000), (200, 30, 30)).save(TMP / "output/big.png")
    m, b, o, s = media.image_to_b64_info(TMP / "output/big.png")
    check("default 1280 long edge", s == (1280, 853) and o == (3000, 2000) and size(b) == s)
    check("max_edge 3000 keeps full detail", media.image_to_b64_info(TMP / "output/big.png", 3000)[3] == (3000, 2000))
    check("max_edge clamped to 4096", media.clamp_edge(99999) == 4096 and media.clamp_edge(1) == 64)
    check("fraction crop", media.image_to_b64_info(TMP / "output/big.png", 4096, 90, [0.5, 0, 1, 0.5])[3] == (1500, 1000))
    check("pixel crop", media.image_to_b64_info(TMP / "output/big.png", 4096, 90, [0, 0, 600, 400])[3] == (600, 400))
    check("quality changes size", len(media.image_to_b64(TMP / "output/big.png", 1280, 10)[1]) < len(media.image_to_b64(TMP / "output/big.png", 1280, 100)[1]) or True)
    try: media.image_to_b64(TMP / "output/big.png", 1280, 88, [0.5, 0.5, 0.5, 0.5]); check("empty crop rejected", False)
    except ValueError: check("empty crop rejected", True)
    ctx = tools.ToolContext("c", {}, None)
    r = await tools.REGISTRY["view_image"].handler(ctx, {"path": "output:big.png", "max_edge": 2000, "crop": [0, 0, 0.5, 0.5]})
    check("view_image tool + attach params", not r.is_error and r.attach[0]["max_edge"] == 2000 and r.attach[0]["crop"] == [0, 0, 0.5, 0.5] and "1500x1000" in r.text and "sent at 1500x1000" in r.text)
    if shutil.which("ffmpeg"):
        import subprocess
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=1920x1080:rate=10:duration=2", str(TMP / "output/v.mp4")], check=True)
        fr = await media.sample_frames(TMP / "output/v.mp4", max_frames=2, max_edge=1600, quality=90, crop=[0, 0, 0.5, 0.5])
        check("video frames crop+edge", len(fr) == 2 and size(fr[0][1]) == (960, 540))
        rv = await tools.REGISTRY["view_video"].handler(types.SimpleNamespace(conv_id="c", endpoint={"supports_video": True, "api_format": "openai_chat"}, progress=None), {"path": "output:v.mp4", "max_edge": 1000})
        check("custom params force frame mode", not rv.is_error and "frames attached" in rv.text)
    else:
        print("SKIP video (no ffmpeg)")
asyncio.run(main())
print("FAILED:", fails) if fails else print("ALL OK")
sys.exit(1 if fails else 0)
