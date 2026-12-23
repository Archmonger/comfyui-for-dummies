"""Repro 15: edit_workflow allows add_node with missing/empty node id (corrupting saved graph) and silently succeeds on remove_node for missing nodes."""
import asyncio, json, os, sys, tempfile, types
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

INFO = {
    "KSampler": {
        "input": {"required": {"seed": ["INT", {"default": 0, "min": 0, "max": 100}]}},
        "output": ["LATENT"], "output_name": ["LATENT"], "display_name": "KSampler", "category": "sampling",
    }
}


async def main():
    app = web.Application()
    app.router.add_get("/object_info", lambda r: web.json_response(INFO))
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    os.environ["COMFYUI_DUMMIES_BASE"] = f"http://127.0.0.1:{port}"

    try:
        ctx = tools.ToolContext("c1", {}, lambda p: asyncio.sleep(0))
        g = {"1": {"class_type": "KSampler", "inputs": {"seed": 7}}}
        r0 = await tools.REGISTRY["save_workflow"].handler(ctx, {"name": "demo", "graph": g})
        assert not r0.is_error, r0.text

        # 1. remove_node on nonexistent node '99'
        r_rem = await tools.REGISTRY["edit_workflow"].handler(
            ctx, {"name": "demo", "operations": [{"op": "remove_node", "node": "99"}]}
        )
        print(f"remove_node('99'): is_error={r_rem.is_error} | {r_rem.text}")

        # 2. add_node omitting 'node' (defaults to empty string '')
        r_add = await tools.REGISTRY["edit_workflow"].handler(
            ctx, {"name": "demo", "operations": [{"op": "add_node", "class_type": "KSampler", "inputs": {"seed": 1}}]}
        )
        print(f"add_node(no node id): is_error={r_add.is_error} | {r_add.text}")

        r_read = await tools.REGISTRY["read_workflow"].handler(ctx, {"name": "demo", "format": "json"})
        saved = json.loads(r_read.text)
        print(f"saved graph keys: {list(saved.keys())}")

        fails = []
        if not r_rem.is_error:
            fails.append("remove_node on nonexistent node '99' returned success and claimed 'removed 99'")
        if "" in saved:
            fails.append("add_node without 'node' saved a corrupted node under empty-string key ''")
        if not fails:
            print("PASS: edit_workflow rejected empty node id and missing remove_node target")
            return 0
        for f in fails:
            print(f"FAIL: {f}")
        return 1
    finally:
        await runner.cleanup()


sys.exit(asyncio.run(main()))
