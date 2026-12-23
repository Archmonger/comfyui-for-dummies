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
"""config.get_endpoint(<unknown id>) silently returns the FIRST endpoint, so the routes' "unknown endpoint" checks never fire:
GET /endpoint-limits?id=<deleted> answers 200 with another model's limits, and PATCH /conversations stores a dangling id.
(A tab opened before an endpoint was deleted on another device sends exactly these.)"""
async def fake_limits(ep): return {**ep, "context_window": ep.get("context_window") or 128000, "max_output_tokens": None}
routes.llm.with_limits = fake_limits
async def main():
    config.save_settings({"endpoints": [{"id": "big", "name": "big", "base_url": "http://127.0.0.1:9/v1", "api_key": "k", "model": "m", "context_window": 1000000}]})
    async with TestClient(TestServer(make_app())) as c:
        r = await c.get("/simple/api/endpoint-limits", params={"id": "deleted-endpoint"})
        print("GET /endpoint-limits?id=deleted-endpoint ->", r.status, await r.text())
        check("limits of an unknown endpoint id -> 404 (routes.py says 'unknown endpoint')", r.status == 404)
        cid = store.create_conversation(endpoint_id="big")["id"]
        r = await c.patch(f"/simple/api/conversations/{cid}", json={"endpoint_id": "deleted-endpoint"})
        print("PATCH endpoint_id=deleted-endpoint ->", r.status, "| stored:", store.get_conversation(cid)["endpoint_id"])
        check("PATCH ignores an endpoint id that does not exist", store.get_conversation(cid)["endpoint_id"] == "big")
asyncio.run(main()); finish()
