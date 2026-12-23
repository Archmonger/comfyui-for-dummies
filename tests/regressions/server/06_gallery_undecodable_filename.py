import asyncio, os, sys, tempfile, types, json
from pathlib import Path
REPO = str(__import__("pathlib").Path(__file__).resolve().parents[3])
TMP = Path(tempfile.mkdtemp(prefix="dummies-regress-"))
for d in ("input", "output", "temp", "user"):
    (TMP / d).mkdir()
fp = types.ModuleType("folder_paths")
fp.get_input_directory = lambda: str(TMP / "input"); fp.get_output_directory = lambda: str(TMP / "output")
fp.get_temp_directory = lambda: str(TMP / "temp"); fp.get_user_directory = lambda: str(TMP / "user"); fp.base_path = str(TMP)
sys.modules["folder_paths"] = fp
os.environ["COMFYUI_DUMMIES_DATA"] = str(TMP / "data")
sys.path.insert(0, REPO)
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from dummies import agent, config, memories, routes, store, tools
fails = []
def check(n, ok):
    print(("PASS " if ok else "FAIL ") + n); ok or fails.append(n)
def make_app():
    app = web.Application(); r = web.RouteTableDef(); routes.register(r); app.add_routes(r); return app
def finish():
    print("ALL OK" if not fails else f"FAILED: {fails}"); sys.exit(1 if fails else 0)
"""One file in ComfyUI's output folder whose name is not valid UTF-8 (e.g. extracted from a zip made on Windows, Latin-1 /
Shift-JIS names) makes the whole Library page fail with a 500 instead of listing the other files."""
from PIL import Image
async def main():
    out = TMP / "output"
    Image.new("RGB", (8, 8)).save(out / "good.png")
    bad = os.fsencode(str(out)) + b"/caf\xe9.png"          # Latin-1 'café.png'
    with open(bad, "wb") as f, open(out / "good.png", "rb") as g:
        f.write(g.read())
    print("files on disk:", os.listdir(os.fsencode(str(out))))
    async with TestClient(TestServer(make_app())) as c:
        r = await c.get("/simple/api/gallery", params={"kind": "image"})
        txt = await r.text()
        print("GET /gallery?kind=image ->", r.status, txt[:160].replace("\n", " "))
        check("gallery lists the folder (200) despite one oddly named file", r.status == 200)
        check("the normal file is listed", r.status == 200 and any(i["name"] == "good.png" for i in json.loads(txt)["items"]))
asyncio.run(main()); finish()
