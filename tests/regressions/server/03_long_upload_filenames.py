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
"""Uploads with long file names: (a) >120 chars loses its extension (name[:120]) so the image is no longer served as an image;
(b) a long non-ASCII name (legal on Windows/macOS: 255 UTF-16 units) exceeds the 255-BYTE limit after the 120-CHAR cut -> 500;
(c) names that fit data/ but not 'dummies_<id>_<name>' silently lose their ComfyUI input copy."""
import aiohttp
from PIL import Image
import io
buf = io.BytesIO(); Image.new("RGB", (8, 8)).save(buf, "PNG"); PNG = buf.getvalue()
async def main():
    async with TestClient(TestServer(make_app())) as c:
        async def up(name):
            # Raw multipart body exactly as browsers send it: the file name is raw UTF-8 inside filename="...".
            body = (b'--BOUND\r\nContent-Disposition: form-data; name="file"; filename="' + name.encode() + b'"\r\nContent-Type: image/png\r\n\r\n'
                    + PNG + b'\r\n--BOUND--\r\n')
            r = await c.post("/simple/api/uploads", data=body, headers={"Content-Type": "multipart/form-data; boundary=BOUND"})
            return r.status, (await r.json() if r.status == 200 else await r.text())
        long_ascii = "a_cinematic_photo_of_" + "x" * 120 + ".png"      # 145 chars, typical prompt-as-filename
        st, j = await up(long_ascii)
        print("(a) upload", len(long_ascii), "char name ->", st, (j[0]["name"][-20:] if st == 200 else j[:120]))
        check("(a) stored name keeps its .png extension", st == 200 and j[0]["name"].endswith(".png"))
        if st == 200:
            m = await c.get(j[0]["url"])
            print("    media ->", m.status, m.headers.get("Content-Type"), "|", m.headers.get("Content-Disposition", "")[:30])
            check("(a) uploaded image is served inline as image/png", m.headers.get("Content-Type") == "image/png" and m.headers.get("Content-Disposition", "").startswith("inline"))
        cjk = "猫" * 100 + ".png"                                       # 100 chars = 304 bytes
        st, j = await up(cjk)
        print("(b) upload 100-CJK-char name ->", st, str(j)[:120])
        check("(b) long non-ASCII file name uploads (no 500)", st == 200)
        cyr = "ж" * 116 + ".png"                                        # 120 chars = 236 bytes: fits data/, but "dummies_<12 hex>_" + name = 257 bytes
        st, j = await up(cyr)
        row = store.get_attachment(j[0]["id"]) if st == 200 else None
        print("(c) upload 120-char Cyrillic name ->", st, "| comfy_name:", (row or {}).get("comfy_name"))
        check("(c) image attachment has a ComfyUI input copy", bool(row and row["comfy_name"] and (TMP / "input" / row["comfy_name"]).exists()))
asyncio.run(main()); finish()
