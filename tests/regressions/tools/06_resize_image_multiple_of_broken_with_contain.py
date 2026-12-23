"""Repro 06: resize_image with multiple_of fails to produce multiple-of dimensions under default fit='contain'."""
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

from PIL import Image
from dummies import tools


async def main():
    Image.new("RGB", (300, 200), (80, 120, 200)).save(TMP / "output" / "wide.png")
    ctx = tools.ToolContext("c1", {"api_format": "openai"}, lambda p: asyncio.sleep(0))

    r = await tools.REGISTRY["resize_image"].handler(
        ctx, {"path": "output:wide.png", "width": 512, "height": 512, "multiple_of": 16}
    )
    assert not r.is_error, r.text
    out = Image.open(r.attach[0]["path"])
    w, h = out.size
    print(f"resize_image result: {r.text.splitlines()[0]}")
    print(f"actual output size: {w}x{h} (w%16={w % 16}, h%16={h % 16})")

    if w % 16 == 0 and h % 16 == 0:
        print("PASS: final width and height are both multiples of 16")
        return 0
    print(f"FAIL: requested multiple_of=16 with width=512, height=512 (default fit='contain'), but output is {w}x{h} ({h} % 16 == {h % 16})!")
    return 1


sys.exit(asyncio.run(main()))
