"""web_image_search ignores Bing HTTP errors (403/429/503), reporting 'No images found.' (non-error) when both providers fail and permanently caching exhausted=True for 10 minutes after a transient page-2 outage. Offline; local aiohttp server (monkeypatches aiohttp.ClientSession)."""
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
from dummies import websearch

PORT = {}
STATE = {"outage": False, "blocked": False, "log": []}

class Patched(aiohttp.ClientSession):
    async def _request(self, method, str_or_url, **kw):
        u = str(str_or_url)
        for h in ("https://duckduckgo.com", "https://www.bing.com"):
            if u.startswith(h + "/"):
                u = f"http://127.0.0.1:{PORT['p']}/{h.split('//')[1]}" + u[len(h):]
        return await super()._request(method, u, **kw)
aiohttp.ClientSession = Patched

async def ddg_home(req):
    STATE["log"].append("ddg_home")
    if STATE["outage"] or STATE["blocked"]:
        return web.Response(status=403 if STATE["blocked"] else 503, text="<html>blocked</html>", content_type="text/html")
    return web.Response(text='<html><script>vqd="4-12345678901234567890";</script></html>', content_type="text/html")

async def ddg_i(req):
    off = int(req.query.get("s", "0")); STATE["log"].append(f"ddg_i:{off}")
    res = [{"title": f"cat {i}", "image": f"https://img.example/cat{i}.jpg", "thumbnail": "t",
            "url": f"https://example.com/p{i}", "width": 800, "height": 600, "source": "Bing"}
           for i in range(off, min(off + 5, 20))]
    return web.json_response({"results": res, "next": "i.js?..."})

async def bing(req):
    STATE["log"].append(f"bing:{req.query.get('first')}")
    if STATE["blocked"]:
        return web.Response(status=429, text="<html>Too many requests</html>", content_type="text/html")
    if STATE["outage"]:
        return web.Response(status=503, text="<html>Service unavailable</html>", content_type="text/html")
    return web.Response(text="<html><ul></ul></html>", content_type="text/html")

async def main():
    websearch._cache.clear()
    app = web.Application()
    app.add_routes([web.get("/duckduckgo.com/", ddg_home), web.get("/duckduckgo.com/i.js", ddg_i), web.get("/www.bing.com/images/async", bing)])
    runner = web.AppRunner(app); await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0); await site.start()
    PORT["p"] = site._server.sockets[0].getsockname()[1]

    # Page 1 succeeds -> 5 cached items
    r1 = await call("web_image_search", {"query": "cats", "results": 5})
    print("1. page 1 (healthy):", r1.is_error, r1.text.splitlines()[0], "|", r1.text.splitlines()[-2])

    # Transient outage during page 2: DDG 503 + Bing 503 -> silently marks cache exhausted=True!
    STATE["outage"] = True
    r2 = await call("web_image_search", {"query": "cats", "results": 5, "next": 5})
    print("2. page 2 (503 outage):", r2.is_error, repr(r2.text))
    check("page-2 provider outage returns an error instead of 'No more images.'", r2.is_error)

    # Providers recover, model retries page 2: poisoned cache returns 'No more images.' without even querying!
    STATE["outage"] = False
    before = len(STATE["log"])
    r3 = await call("web_image_search", {"query": "cats", "results": 5, "next": 5})
    print("3. page 2 retry after recovery:", r3.is_error, repr(r3.text[:80]), "| new network calls:", STATE["log"][before:])
    check("retrying page 2 after outage ends actually fetches page 2 (cache not poisoned as exhausted)", "cat 5" in r3.text)

    # Fresh query when DDG=403 and Bing=429: returns non-error 'No images found.'!
    STATE["blocked"] = True
    r4 = await call("web_image_search", {"query": "dogs"})
    print("4. fresh query (DDG 403 + Bing 429):", r4.is_error, repr(r4.text))
    check("both providers returning HTTP 403/429 returns an error instead of 'No images found.'", r4.is_error)

    await runner.cleanup()

asyncio.run(main())
done()
