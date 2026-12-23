"""Repro 07: rotate_image silently performs a vertical flip when given invalid flip values like 'none' or 'h'."""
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
    # Top half RED, bottom half BLUE
    im = Image.new("RGB", (64, 64))
    im.paste((255, 0, 0), (0, 0, 64, 32))
    im.paste((0, 0, 255), (0, 32, 64, 64))
    im.save(TMP / "output" / "rb.png")

    ctx = tools.ToolContext("c1", {"api_format": "openai"}, lambda p: asyncio.sleep(0))

    # Baseline: pure 180-degree rotation puts BLUE on top, RED on bottom
    r_plain = await tools.REGISTRY["rotate_image"].handler(ctx, {"path": "output:rb.png", "degrees": 180})
    assert not r_plain.is_error, r_plain.text
    plain_top = Image.open(r_plain.attach[0]["path"]).getpixel((32, 10))

    # Bug trigger: model passes flip='none' alongside degrees=180
    r_none = await tools.REGISTRY["rotate_image"].handler(ctx, {"path": "output:rb.png", "degrees": 180, "flip": "none"})
    print(f"rotate_image(degrees=180, flip='none'): is_error={r_none.is_error} | {r_none.text.splitlines()[0]}")
    if r_none.is_error:
        print("PASS: invalid flip value rejected with an error")
        return 0
    none_top = Image.open(r_none.attach[0]["path"]).getpixel((32, 10))
    print(f"top pixel with plain 180°={plain_top}, with flip='none' + 180°={none_top}")
    if none_top == plain_top:
        print("PASS: flip='none' did not flip the image")
        return 0
    print(f"FAIL: rotate_image accepted flip='none' and silently applied FLIP_TOP_BOTTOM (top pixel {none_top} != expected {plain_top})!")
    return 1


sys.exit(asyncio.run(main()))
