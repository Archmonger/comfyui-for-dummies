"""web_search ignores HTTP error/challenge status codes (202/503) and returns non-error; web_reverse_image_search accepts invalid base64 (like 'output:cat.png' or '') via validate=False, misreports TinEye 429 upload errors, and loops on negative page. Offline; local aiohttp server (monkeypatches aiohttp.ClientSession)."""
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
import base64
import aiohttp
from aiohttp import web

PORT = {}
TIN_MODE = {"upload_status": 302, "uploads": 0}

class Patched(aiohttp.ClientSession):
    async def _request(self, method, str_or_url, **kw):
        u = str(str_or_url)
        for h in ("https://html.duckduckgo.com", "https://tineye.com"):
            if u.startswith(h + "/"):
                u = f"http://127.0.0.1:{PORT['p']}/{h.split('//')[1]}" + u[len(h):]
        return await super()._request(method, u, **kw)
aiohttp.ClientSession = Patched

async def ddg_html(req):
    q = (await req.post()).get("q", "")
    if q == "challenge":
        return web.Response(status=202, text="<html><body>Complete challenge</body></html>", content_type="text/html")
    return web.Response(status=503, text="<html><body>503 Service Unavailable</body></html>", content_type="text/html")

async def tin_search(req):
    await req.read()
    TIN_MODE["uploads"] += 1
    if TIN_MODE["upload_status"] != 302:
        return web.Response(status=TIN_MODE["upload_status"], text="Too Many Requests")
    raise web.HTTPFound(f"http://127.0.0.1:{PORT['p']}/tineye.com/search/0123456789abcdef0123456789abcdef")

async def tin_res(req):
    return web.json_response({
        "pages": 1,
        "matches": [{"width": 100, "height": 100, "image_url": "https://img.example/1.jpg",
                     "domains": [{"domain": "example.com", "backlinks": [{"backlink": "https://example.com/p", "url": "https://img.example/1.jpg", "crawl_date": "2026-01-01"}]}]}],
    })

async def main():
    app = web.Application()
    app.add_routes([
        web.post("/html.duckduckgo.com/html/", ddg_html),
        web.post("/tineye.com/search", tin_search),
        web.get("/tineye.com/search/{h}", lambda r: web.Response(text="ok")),
        web.get("/tineye.com/api/v1/result_json/", tin_res),
    ])
    runner = web.AppRunner(app); await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0); await site.start()
    PORT["p"] = site._server.sockets[0].getsockname()[1]

    # 1. web_search ignores HTTP 202 bot challenge and HTTP 503
    r1 = await call("web_search", {"query": "challenge"})
    r2 = await call("web_search", {"query": "outage"})
    print("1. web_search HTTP 202:", r1.is_error, repr(r1.text))
    print("2. web_search HTTP 503:", r2.is_error, repr(r2.text))
    check("web_search reports HTTP 202 bot-challenge as is_error=True", r1.is_error)
    check("web_search reports HTTP 503 outage as is_error=True", r2.is_error)

    # 2. web_reverse_image_search with non-base64 ref 'output:cat.png' or empty '' uploads junk bytes instead of rejecting
    r3 = await call("web_reverse_image_search", {"content": "output:cat.png", "type": "StringEncodedImage"})
    r4 = await call("web_reverse_image_search", {"content": "", "type": "StringEncodedImage"})
    print("3. reverse search invalid base64 'output:cat.png':", r3.is_error, "| TinEye uploads sent:", TIN_MODE["uploads"])
    check("invalid base64 'output:cat.png' is rejected locally without uploading junk to TinEye", r3.is_error and TIN_MODE["uploads"] == 0)
    check("empty StringEncodedImage is rejected locally", r4.is_error)

    # 3. TinEye upload HTTP 429 misreported as 'TinEye did not accept the uploaded image'
    TIN_MODE["upload_status"] = 429
    r5 = await call("web_reverse_image_search", {"content": base64.b64encode(b"\x89PNGfake").decode(), "type": "StringEncodedImage"})
    print("4. TinEye upload HTTP 429:", r5.is_error, repr(r5.text))
    check("TinEye upload HTTP 429 reports HTTP 429 status (not misleading 'did not accept the uploaded image')", "429" in r5.text)

    # 4. Negative page number returns bogus next_page=-1 even when total_pages=1
    r6 = await call("web_reverse_image_search", {"content": "https://example.com/a.jpg", "type": "URL", "page": -2})
    print("5. TinEye page=-2 (total_pages=1):", r6.is_error, repr(r6.text.splitlines()[-1]))
    check("TinEye page=-2 with total_pages=1 returns 'No more pages.' (not next_page=-1)", "next_page=" not in r6.text)

    await runner.cleanup()

asyncio.run(main())
done()
