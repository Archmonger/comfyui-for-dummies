"""Repro 01: delete_workflow destroys an unrelated user editor workflow sharing the same name."""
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
from dummies import tools, config, comfy_ops as ops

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
        # 1. User already has a hand-crafted ComfyUI editor workflow named 'portrait'.
        user_wf = ops.user_workflows_dir() / "portrait.json"
        user_wf.parent.mkdir(parents=True, exist_ok=True)
        user_wf.write_text(json.dumps({"nodes": [], "links": [], "extra": {"author": "user"}}))

        # 2. Assistant saves/forks its own workflow with the same name 'portrait'.
        ctx = tools.ToolContext("c1", {}, lambda p: asyncio.sleep(0))
        g = {"1": {"class_type": "KSampler", "inputs": {"seed": 42}}}
        r_save = await tools.REGISTRY["save_workflow"].handler(ctx, {"name": "portrait", "graph": g})
        assert not r_save.is_error, r_save.text
        assert user_wf.exists(), "save_workflow should not overwrite user's editor workflow"

        # 3. list_workflows shows them as two distinct entries: (for-dummies) and (editor).
        r_list = await tools.REGISTRY["list_workflows"].handler(ctx, {})
        print("list_workflows before delete:\n" + r_list.text)

        # 4. Enable delete_workflow and delete 'portrait'.
        s = config.load_settings()
        s["allow_delete_workflows"] = True
        config.settings_path().write_text(json.dumps(s))

        r_del = await tools.REGISTRY["delete_workflow"].handler(ctx, {"name": "portrait"})
        print("delete_workflow result:", r_del.text)

        # Both the assistant's copy AND the user's original editor workflow were deleted in one call.
        user_still_exists = user_wf.exists()
        if user_still_exists:
            print("PASS: user's original editor workflow was preserved")
            return 0
        print(f"FAIL: delete_workflow('portrait') deleted user's editor workflow {user_wf} alongside the assistant's copy!")
        return 1
    finally:
        await runner.cleanup()


sys.exit(asyncio.run(main()))
