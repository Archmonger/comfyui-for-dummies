"""fetch_url dumps raw binary for PDFs and uppercase Content-Type, skips HTML stripping for uppercase TEXT/HTML, garbles non-UTF-8 <meta charset> pages, and wipes out ASP.NET <form>-wrapped page bodies. Offline; local aiohttp server (monkeypatches _ip_public)."""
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
from aiohttp import web

tools._ip_public = lambda ip: True   # bypass SSRF guard for local 127.0.0.1 test server only

async def main():
    cyr = "Привет, мир! ComfyUI тест."
    app = web.Application()
    app.add_routes([
        web.get("/paper.pdf", lambda r: web.Response(body=b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n" + bytes(range(256)) * 10, headers={"Content-Type": "application/pdf"})),
        web.get("/upper.png", lambda r: web.Response(body=b"\x89PNG\r\n\x1a\n" + bytes(range(256)), headers={"Content-Type": "IMAGE/PNG"})),
        web.get("/upper.html", lambda r: web.Response(body=b"<html><head><title>T</title><script>var secret=1;</script></head><body><p>Hello</p></body></html>", headers={"Content-Type": "TEXT/HTML; charset=UTF-8"})),
        web.get("/cp1251", lambda r: web.Response(body=f'<html><head><meta charset="windows-1251"><title>Тест</title></head><body><p>{cyr}</p></body></html>'.encode("cp1251"), headers={"Content-Type": "text/html"})),
        web.get("/page.aspx", lambda r: web.Response(text='<html><head><title>Minutes</title></head><body><form id="aspnetForm" method="post"><div id="content"><h1>Meeting</h1><p>Budget approved: 4.2 million.</p></div></form></body></html>', content_type="text/html")),
    ])
    runner = web.AppRunner(app); await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0); await site.start()
    base = f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}"

    r1 = await call("fetch_url", {"url": base + "/paper.pdf"})
    print("1. PDF:", repr(r1.text[:80]))
    check("application/pdf is recognized as binary instead of dumping raw bytes", r1.text.startswith("Binary content") or r1.is_error)

    r2 = await call("fetch_url", {"url": base + "/upper.png"})
    print("2. IMAGE/PNG:", repr(r2.text[:80]))
    check("uppercase IMAGE/PNG is recognized as binary", r2.text.startswith("Binary content") or r2.is_error)

    r3 = await call("fetch_url", {"url": base + "/upper.html"})
    print("3. TEXT/HTML:", repr(r3.text[:100]))
    check("uppercase TEXT/HTML is parsed via html_to_text (no raw <script> tags)", "<script>" not in r3.text)

    r4 = await call("fetch_url", {"url": base + "/cp1251"})
    print("4. cp1251 <meta charset>:", repr(r4.text))
    check("non-UTF-8 HTML with <meta charset='windows-1251'> decodes Cyrillic instead of U+FFFD", "Привет" in r4.text and "\ufffd" not in r4.text)

    r5 = await call("fetch_url", {"url": base + "/page.aspx"})
    print("5. ASP.NET <form>-wrapped page:", repr(r5.text))
    check("page content inside <form> wrapper is preserved", "4.2 million" in r5.text)

    await runner.cleanup()

asyncio.run(main())
done()
