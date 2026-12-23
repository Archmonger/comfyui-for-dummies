"""huggingface_download rejects symlinked ComfyUI model folders, reports the wrong loader filename for subfolders, treats save_as='..' as 'Already installed', and leaves empty directories after HTTP 404. Offline; local aiohttp server (monkeypatches aiohttp.ClientSession)."""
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
import aiohttp
from aiohttp import web

PORT = {}
class Patched(aiohttp.ClientSession):
    async def _request(self, method, str_or_url, **kw):
        u = str(str_or_url)
        if u.startswith("https://huggingface.co/"):
            u = f"http://127.0.0.1:{PORT['p']}" + u[len("https://huggingface.co"):]
        return await super()._request(method, u, **kw)
aiohttp.ClientSession = Patched

async def hf_resolve(req):
    if "missing" in req.path:
        raise web.HTTPNotFound()
    return web.Response(body=b"W" * 4096, headers={"Content-Type": "application/octet-stream"})

async def main():
    app = web.Application()
    app.add_routes([web.get("/{tail:.*}", hf_resolve)])
    runner = web.AppRunner(app); await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0); await site.start()
    PORT["p"] = site._server.sockets[0].getsockname()[1]

    models = TMP / "models"
    # 1. Symlinked model folder (common on Linux ComfyUI rigs with models on another drive/NAS)
    big = TMP / "bigdisk" / "checkpoints"; big.mkdir(parents=True)
    (models / "checkpoints").symlink_to(big)
    r1 = await call("huggingface_download", {"repo_id": "org/repo", "filename": "sd.safetensors", "folder": "checkpoints"})
    print("1. symlinked checkpoints:", r1.is_error, r1.text)
    check("huggingface_download succeeds for symlinked ComfyUI/models/checkpoints", not r1.is_error and (big / "sd.safetensors").is_file())

    # 2. Subfolder inside a model type (e.g. loras/wan22): ComfyUI loaders expect 'wan22/my.safetensors', NOT 'my.safetensors'
    r2 = await call("huggingface_download", {"repo_id": "org/repo", "filename": "my.safetensors", "folder": "loras/wan22"})
    print("2. subfolder loras/wan22:", r2.is_error, r2.text)
    check("huggingface_download tells model to use 'wan22/my.safetensors' (not bare 'my.safetensors')", "'wan22/my.safetensors'" in r2.text)

    # 3. save_as=".." resolves to dest_dir/.. (models/), exists -> falsely reports 'Already installed: loras/..'
    r3 = await call("huggingface_download", {"repo_id": "org/repo", "filename": "m.safetensors", "folder": "loras", "save_as": ".."})
    print("3. save_as='..':", r3.is_error, r3.text)
    check("huggingface_download rejects save_as='..' as an error instead of 'Already installed'", r3.is_error)

    # 4. HTTP 404 creates an empty junk folder inside models/ before checking response status
    r4 = await call("huggingface_download", {"repo_id": "org/missing", "filename": "x.safetensors", "folder": "Lora_typo"})
    print("4. 404 on new folder:", r4.is_error, r4.text, "| exists:", (models / "Lora_typo").exists())
    check("failed 404 download does not leave empty models/Lora_typo directory behind", not (models / "Lora_typo").exists())

    await runner.cleanup()

asyncio.run(main())
done()
