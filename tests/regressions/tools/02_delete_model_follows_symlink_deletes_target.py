"""Repro 02: delete_model follows symlinks inside the model folder and unlinks the real target file."""
import asyncio, json, os, sys, tempfile, types
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="dummies-regress-"))
for d in ("input", "output", "temp", "user", "models/checkpoints/real"):
    (TMP / d).mkdir(parents=True)
fp = types.ModuleType("folder_paths")
fp.get_input_directory = lambda: str(TMP / "input")
fp.get_output_directory = lambda: str(TMP / "output")
fp.get_temp_directory = lambda: str(TMP / "temp")
fp.get_user_directory = lambda: str(TMP / "user")
fp.base_path = str(TMP)
fp.folder_names_and_paths = {"checkpoints": ([str(TMP / "models/checkpoints")], {})}
fp.get_folder_paths = lambda f: fp.folder_names_and_paths[f][0]
sys.modules["folder_paths"] = fp
os.environ["COMFYUI_DUMMIES_DATA"] = str(TMP / "data")
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[3]))

from dummies import tools, config


async def main():
    s = config.load_settings()
    s["allow_delete_models"] = True
    config.settings_path().write_text(json.dumps(s))

    ck = TMP / "models/checkpoints"
    real_weights = ck / "real" / "flux_base.safetensors"
    real_weights.write_bytes(b"WEIGHTS" * 1000)
    alias_link = ck / "alias.safetensors"
    alias_link.symlink_to(real_weights)

    ctx = tools.ToolContext("c1", {}, lambda p: asyncio.sleep(0))
    r = await tools.REGISTRY["delete_model"].handler(ctx, {"folder": "checkpoints", "filename": "alias.safetensors"})
    print("delete_model result:", r.text)
    print(f"real_weights.exists()={real_weights.exists()}, alias_link.is_symlink()={alias_link.is_symlink()}")

    ok = real_weights.exists() and not alias_link.is_symlink()
    if ok:
        print("PASS: symlink removed and target weights preserved")
        return 0
    print("FAIL: delete_model unlinked the resolved target file (real/flux_base.safetensors) and left a dangling symlink (alias.safetensors)!")
    return 1


sys.exit(asyncio.run(main()))
