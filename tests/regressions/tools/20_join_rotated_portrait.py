"""join_videos ignores rotation metadata: two portrait phone clips (landscape-coded + 90deg display matrix) are joined into a LANDSCAPE canvas with the picture shrunk between black bars. Offline; needs ffmpeg/ffprobe."""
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
from PIL import Image

async def main():
    # A phone held upright records 320x240 coded frames plus a 90-degree rotation tag; every player shows 240x320.
    ff("-f", "lavfi", "-i", "color=c=red:s=320x240:r=24:d=2", "-f", "lavfi", "-i", "sine=f=440:d=2", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(OUT / "coded.mp4"))
    ff("-display_rotation", "90", "-i", str(OUT / "coded.mp4"), "-c", "copy", str(OUT / "phone.mp4"))
    sd = ffprobe(OUT / "phone.mp4", "stream=width,height:stream_side_data=rotation", "-select_streams", "v:0")["streams"][0]
    print("phone.mp4 coded size", (sd["width"], sd["height"]), "rotation tag", sd["side_data_list"][0]["rotation"], "-> displayed as 240x320")

    # the pack's own trim_video shows what an upright re-encode of this clip looks like
    await call("trim_video", {"path": "output:phone.mp4", "start_frame": 10})
    t = await media.video_info(OUT / "edits/phone_trim.mp4")
    print("trim_video of the same clip ->", (t["width"], t["height"]))

    r = await call("join_videos", {"paths": ["output:phone.mp4", "output:phone.mp4"]})
    print("join_videos ->", " | ".join(r.text.splitlines()[:2]))
    j = await media.video_info(OUT / "edits/phone_joined.mp4")
    check(f"joined clip keeps the portrait display size 240x320; got {j['width']}x{j['height']}", (j["width"], j["height"]) == (240, 320))
    await call("extract_video_frame", {"path": "output:edits/phone_joined.mp4", "frame": 0, "filename": "joined0"})
    im = Image.open(OUT / "edits/joined0.png").convert("RGB")
    left, mid = im.getpixel((5, im.height // 2)), im.getpixel((im.width // 2, im.height // 2))
    check(f"the picture fills the frame (no black bars): left-edge pixel {left}, centre pixel {mid}", left[0] > 150 and mid[0] > 150)

asyncio.run(main())
done()
