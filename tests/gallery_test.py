"""Offline test of gallery sort/filter and media download headers."""
import asyncio, os, sys, tempfile, time, types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="dummies-gal-"))
for d in ("input", "output/sub", "temp", "user"):
    (TMP / d).mkdir(parents=True)
fp = types.ModuleType("folder_paths")
fp.get_input_directory = lambda: str(TMP / "input"); fp.get_output_directory = lambda: str(TMP / "output")
fp.get_temp_directory = lambda: str(TMP / "temp"); fp.get_user_directory = lambda: str(TMP / "user"); fp.base_path = str(TMP)
sys.modules["folder_paths"] = fp
os.environ["COMFYUI_DUMMIES_DATA"] = str(TMP / "data")
sys.path.insert(0, str(ROOT))
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from PIL import Image
from dummies import routes

fails = []
def check(n, ok):
    print(("PASS " if ok else "FAIL ") + n); ok or fails.append(n)

async def main():
    now = time.time()
    for name, size, age in (("b_cat.png", 10, 0), ("a_dog.png", 50, 5), ("c_cat_old.png", 30, 40)):
        Image.new("RGB", (size, size)).save(TMP / "output" / name)
        os.utime(TMP / "output" / name, (now - age * 86400, now - age * 86400))
    (TMP / "output/sub/x.mp4").write_bytes(b"0" * 5)
    app = web.Application(); r = web.RouteTableDef(); routes.register(r); app.add_routes(r)
    async with TestClient(TestServer(app)) as c:
        async def names(**q):
            j = await (await c.get("/simple/api/gallery", params={"kind": "image", **q})).json()
            return [i["name"] for i in j["items"]]
        check("default newest first", await names() == ["b_cat.png", "a_dog.png", "c_cat_old.png"])
        check("oldest first", (await names(sort="old"))[0] == "c_cat_old.png")
        check("name A-Z", await names(sort="name") == ["a_dog.png", "b_cat.png", "c_cat_old.png"])
        check("name Z-A", (await names(sort="name_desc"))[0] == "c_cat_old.png")
        check("size big/small", (await names(sort="big"))[0] == "a_dog.png" and (await names(sort="small"))[0] == "b_cat.png")
        check("filter by name", sorted(await names(q="cat")) == ["b_cat.png", "c_cat_old.png"])
        check("filter by age", sorted(await names(age_days="7")) == ["a_dog.png", "b_cat.png"])
        check("combined", await names(q="cat", age_days="7") == ["b_cat.png"])
        ok = await c.get("/simple/api/media", params={"ref": "output:b_cat.png"})
        check("image inline with filename", ok.status == 200 and ok.headers["Content-Disposition"].startswith("inline") and "b_cat.png" in ok.headers["Content-Disposition"])
        dl = await c.get("/simple/api/media", params={"ref": "output:b_cat.png", "download": "1"})
        check("download=1 forces attachment", dl.headers["Content-Disposition"].startswith("attachment"))
        vid = await c.get("/simple/api/media", params={"ref": "output:sub/x.mp4"})
        check("video inline", vid.headers["Content-Disposition"].startswith("inline"))
asyncio.run(main())
print("FAILED:", fails) if fails else print("ALL OK")
sys.exit(1 if fails else 0)
