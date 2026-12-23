"""Repro 08: run_workflow's documented seed=-1 randomization ignores node max (e.g. 2^31-1) and fails its own validation."""
import asyncio, os, sys, tempfile, types
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="dummies-regress-"))
for d in ("input", "output", "temp", "user"):
    (TMP / d).mkdir(parents=True)
fp = types.ModuleType("folder_paths")
fp.get_input_directory = lambda: str(TMP / "input")
fp.get_output_directory = lambda: str(TMP / "output")
fp.get_temp_directory = lambda: str(TMP / "temp")
fp.get_user_directory = lambda: str(TMP / "user")
fp.base_path = str(TMP)
sys.modules["folder_paths"] = fp
os.environ["COMFYUI_DUMMIES_DATA"] = str(TMP / "data")
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[3]))

from aiohttp import web
from dummies import tools

# Many ComfyUI API / Flux / Wan / custom nodes declare seed with max=2147483647 (int32 max).
INFO = {
    "ApiImageNode": {
        "input": {
            "required": {
                "seed": ["INT", {"default": 0, "min": 0, "max": 2147483647, "control_after_generate": True}],
                "prompt": ["STRING", {"multiline": True}],
            }
        },
        "output": ["IMAGE"], "output_name": ["IMAGE"],
        "display_name": "Api Image Node", "category": "api", "output_node": True,
    }
}


async def main():
    app = web.Application()
    app.router.add_get("/object_info", lambda r: web.json_response(INFO))
    app.router.add_post("/prompt", lambda r: web.json_response({"prompt_id": "p1", "number": 1, "node_errors": {}}))
    app.router.add_get("/history/{pid}", lambda r: web.json_response({
        "p1": {"status": {"status_str": "success", "completed": True, "messages": []},
               "outputs": {"1": {"images": [{"filename": "ok.png", "subfolder": "", "type": "output"}]}}}
    }))
    app.router.add_get("/queue", lambda r: web.json_response({"queue_running": [], "queue_pending": []}))

    async def ws(req):
        w = web.WebSocketResponse()
        await w.prepare(req)
        async for _ in w:
            pass
        return w

    app.router.add_get("/ws", ws)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    os.environ["COMFYUI_DUMMIES_BASE"] = f"http://127.0.0.1:{port}"

    try:
        ctx = tools.ToolContext("c1", {}, lambda p: asyncio.sleep(0))
        graph = {"1": {"class_type": "ApiImageNode", "inputs": {"seed": 0, "prompt": "a red fox"}}}

        # Deterministic check across 5 runs (probability all 5 fall under 2^31 by luck is < 10^-25)
        failures = []
        for i in range(5):
            r = await tools.REGISTRY["run_workflow"].handler(ctx, {"graph": graph, "inputs": {"1.seed": -1}})
            if r.is_error:
                failures.append(r.text)
        if not failures:
            print("PASS: seed=-1 randomized within node max [0, 2147483647]")
            return 0
        print(f"FAIL: run_workflow with inputs={{'1.seed': -1}} failed {len(failures)}/5 times due to 48-bit seed exceeding max=2147483647:")
        print("  " + failures[0].replace("\n", " | "))
        return 1
    finally:
        await runner.cleanup()


sys.exit(asyncio.run(main()))
