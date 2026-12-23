"""Repro 17: resolve_ref accepts directories ('output:', 'output:subdir'), causing read_file to crash with IsADirectoryError and display_result to emit empty/broken media URLs."""
import asyncio, os, sys, tempfile, types
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="dummies-regress-"))
for d in ("input", "output/subdir", "temp", "user"):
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

from dummies import tools


async def main():
    ctx = tools.ToolContext("c1", {"api_format": "openai"}, lambda p: asyncio.sleep(0))
    fails = []

    p_root = tools.resolve_ref("output:")
    p_sub = tools.resolve_ref("output:subdir")
    print(f"resolve_ref('output:') = {p_root}")
    print(f"resolve_ref('output:subdir') = {p_sub}")

    # 1. read_file on directory ref -> unhandled IsADirectoryError crash
    try:
        r_read = await tools.REGISTRY["read_file"].handler(ctx, {"path": "output:subdir"})
        print(f"read_file('output:subdir'): is_error={r_read.is_error} | {r_read.text}")
        if not r_read.is_error:
            fails.append("read_file accepted a directory without error")
    except IsADirectoryError as e:
        print(f"read_file('output:subdir'): CRASH IsADirectoryError: {e}")
        fails.append(f"read_file crashed with unhandled IsADirectoryError on 'output:subdir'")

    # 2. display_result on 'output:' -> succeeds with empty /simple/api/media?ref=
    r_disp = await tools.REGISTRY["display_result"].handler(ctx, {"items": [{"path": "output:"}]})
    print(f"display_result('output:'): is_error={r_disp.is_error} | text={r_disp.text!r} | present={r_disp.present}")
    if not r_disp.is_error:
        fails.append(f"display_result('output:') succeeded and emitted broken URL {r_disp.present[0]['url']!r}")

    if not fails:
        print("PASS: resolve_ref rejected directory refs cleanly")
        return 0
    for f in fails:
        print(f"FAIL: {f}")
    return 1


sys.exit(asyncio.run(main()))
