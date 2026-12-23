"""download_url tells the model to use an input filename that was never copied into ComfyUI's input/ folder, omits audio extension on extensionless URLs, and saves WebP as .jpg. Offline; local aiohttp server (monkeypatches _ip_public)."""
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
import io
from aiohttp import web
from PIL import Image

tools._ip_public = lambda ip: True   # bypass SSRF guard for local 127.0.0.1 test server only

async def main():
    buf_png = io.BytesIO(); Image.new("RGB", (8, 8), "red").save(buf_png, "PNG")
    buf_webp = io.BytesIO(); Image.new("RGB", (8, 8), "blue").save(buf_webp, "WEBP")

    app = web.Application()
    app.add_routes([
        web.get("/api/download/12345", lambda r: web.Response(body=buf_png.getvalue(), headers={"Content-Type": "application/octet-stream"})),
        web.get("/assets/model.glb", lambda r: web.Response(body=b"glTF" + b"\x00" * 32, headers={"Content-Type": "model/gltf-binary"})),
        web.get("/track/42", lambda r: web.Response(body=b"ID3" + b"\x00" * 32, headers={"Content-Type": "audio/mpeg"})),
        web.get("/img/99", lambda r: web.Response(body=buf_webp.getvalue(), headers={"Content-Type": "image/webp"})),
    ])
    runner = web.AppRunner(app); await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0); await site.start()
    base = f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}"

    in_dir = TMP / "input"
    # 1. Extensionless octet-stream URL (common on S3/Civitai/CDN): NOT copied to input/, yet tool claims it is!
    r1 = await call("download_url", {"url": base + "/api/download/12345"})
    print("1. octet-stream:", r1.is_error, r1.text)
    claimed1 = r1.text.split("'")[1] if "'" in r1.text else ""
    check(f"claimed input filename '{claimed1}' actually exists in ComfyUI input/ (input dir: {[p.name for p in in_dir.iterdir()]})",
          (in_dir / claimed1).is_file())

    # 2. Non-image/video/audio file (e.g. .glb 3D mesh for Load3D): NOT copied to input/, yet tool claims it is!
    r2 = await call("download_url", {"url": base + "/assets/model.glb"})
    print("2. model.glb:", r2.is_error, r2.text)
    claimed2 = r2.text.split("'")[1] if "'" in r2.text else ""
    check(f"claimed input filename '{claimed2}' actually exists in ComfyUI input/", (in_dir / claimed2).is_file())

    # 3. Audio URL with no extension: audio/mpeg gets NO extension appended (unlike png/jpg/mp4)
    r3 = await call("download_url", {"url": base + "/track/42"})
    print("3. audio/mpeg:", r3.is_error, r3.text)
    claimed3 = r3.text.split("'")[1] if "'" in r3.text else ""
    check(f"audio/mpeg URL gets an audio file extension (got '{claimed3}')", Path(claimed3).suffix.lower() in (".mp3", ".mpeg"))

    # 4. WebP URL with no extension gets saved with .jpg suffix despite WebP bytes
    r4 = await call("download_url", {"url": base + "/img/99"})
    print("4. image/webp:", r4.is_error, r4.text)
    claimed4 = r4.text.split("'")[1] if "'" in r4.text else ""
    check(f"image/webp URL gets .webp extension rather than .jpg (got '{claimed4}')", Path(claimed4).suffix.lower() == ".webp")

    await runner.cleanup()

asyncio.run(main())
done()
