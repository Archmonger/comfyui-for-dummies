"""Network timeouts raise asyncio.TimeoutError with empty str(e), causing download_url to return a completely blank error '' and fetch_url/huggingface_search/web_search to return truncated prefixes like 'Fetch failed: '. Offline; local aiohttp server (monkeypatches _ip_public and ClientSession/ClientTimeout)."""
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

tools._ip_public = lambda ip: True
RealTimeout = aiohttp.ClientTimeout
PORT = {}

class Patched(aiohttp.ClientSession):
    async def _request(self, method, str_or_url, **kw):
        u = str(str_or_url)
        for h in ("https://huggingface.co", "https://html.duckduckgo.com"):
            if u.startswith(h + "/"):
                u = f"http://127.0.0.1:{PORT['p']}/{h.split('//')[1]}" + u[len(h):]
        return await super()._request(method, u, **kw)
aiohttp.ClientSession = Patched

async def slow(req):
    resp = web.StreamResponse(headers={"Content-Type": "text/html"})
    await resp.prepare(req)
    await resp.write(b"<html>start")
    await asyncio.sleep(2)
    return resp

async def main():
    app = web.Application()
    app.add_routes([
        web.get("/slow", slow),
        web.get("/slow.png", slow),
        web.get("/huggingface.co/api/models", slow),
        web.post("/html.duckduckgo.com/html/", slow),
    ])
    runner = web.AppRunner(app); await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0); await site.start()
    PORT["p"] = site._server.sockets[0].getsockname()[1]
    base = f"http://127.0.0.1:{PORT['p']}"

    # Shorten timeout to 0.5s so repro finishes quickly; same asyncio.TimeoutError is raised as after 30s/60s/300s.
    aiohttp.ClientTimeout = lambda **kw: RealTimeout(**{**kw, "total": 0.5} if kw.get("total") else kw)
    try:
        r_dl = await call("download_url", {"url": base + "/slow.png"})
        r_fu = await call("fetch_url", {"url": base + "/slow"})
        r_hf = await call("huggingface_search", {"query": "flux"})
        r_ws = await call("web_search", {"query": "flux"})
    finally:
        aiohttp.ClientTimeout = RealTimeout
        await runner.cleanup()

    print("download_url timeout:", r_dl.is_error, repr(r_dl.text))
    print("fetch_url timeout:", r_fu.is_error, repr(r_fu.text))
    print("huggingface_search timeout:", r_hf.is_error, repr(r_hf.text))
    print("web_search timeout:", r_ws.is_error, repr(r_ws.text))
    check("download_url timeout returns a non-empty descriptive error", r_dl.is_error and bool(r_dl.text.strip()))
    check("fetch_url timeout includes reason (not trailing 'Fetch failed: ')", r_fu.is_error and not r_fu.text.endswith(": "))
    check("huggingface_search timeout includes reason (not trailing ': ')", r_hf.is_error and not r_hf.text.endswith(": "))
    check("web_search timeout includes reason (not trailing ': ')", r_ws.is_error and not r_ws.text.endswith(": "))

asyncio.run(main())
done()
