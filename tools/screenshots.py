"""Regenerate the README screenshots from synthetic data (never touches a live ComfyUI instance).

    uv run --with aiohttp --with pillow --with beautifulsoup4 --with playwright tools/screenshots.py

Starts the real chat backend against a throwaway data directory and a fake `folder_paths`, seeds fake
conversations and generated placeholder images, then captures docs/*.png with headless Chromium.
Set CHROMIUM=/path/to/chrome if Playwright's own browser is not installed.
"""
from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import sys
import tempfile
import time
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs"
TMP = Path(tempfile.mkdtemp(prefix="dummies-shots-"))
for d in ("input", "output", "temp", "user"):
    (TMP / d).mkdir()

# --- isolate from any real ComfyUI -------------------------------------------------------------
fp = types.ModuleType("folder_paths")
fp.get_input_directory = lambda: str(TMP / "input")
fp.get_output_directory = lambda: str(TMP / "output")
fp.get_temp_directory = lambda: str(TMP / "temp")
fp.get_user_directory = lambda: str(TMP / "user")
fp.base_path = str(TMP)
sys.modules["folder_paths"] = fp
os.environ["COMFYUI_DUMMIES_DATA"] = str(TMP / "data")

# the package's __init__ only registers routes inside ComfyUI, so importing it here is side-effect free
sys.path.insert(0, str(ROOT))
from dummies import config, routes, store  # noqa: E402
from PIL import Image, ImageDraw, ImageFilter  # noqa: E402
from aiohttp import web  # noqa: E402


def art(name: str, top: tuple, bottom: tuple, size=(768, 512), sun=None) -> str:
    """Soft synthetic landscape so screenshots are reproducible without real generations."""
    w, h = size
    im = Image.new("RGB", size)
    px = im.load()
    for y in range(h):
        t = y / (h - 1)
        c = tuple(int(top[i] * (1 - t) + bottom[i] * t) for i in range(3))
        for x in range(w):
            px[x, y] = c
    dr = ImageDraw.Draw(im)
    if sun:
        dr.ellipse((sun[0] - 60, sun[1] - 60, sun[0] + 60, sun[1] + 60), fill=(255, 236, 190))
    for k, (col, base) in enumerate([((40, 52, 80), 0.62), ((26, 34, 58), 0.74), ((14, 18, 34), 0.86)]):
        pts = [(0, h)]
        for x in range(0, w + 32, 32):
            pts.append((x, int(h * base + 38 * ((x * (k + 3) * 7919) % 97 / 97 - 0.5) * 2)))
        pts.append((w, h))
        dr.polygon(pts, fill=col)
    im = im.filter(ImageFilter.GaussianBlur(0.8))
    p = TMP / "output" / name
    im.save(p)
    return "output:" + name


SUNSET = art("sunset_00001_.png", (255, 170, 110), (60, 40, 90), sun=(540, 190))
SUNSET2 = art("sunset_00002_.png", (255, 140, 120), (50, 30, 80), sun=(250, 210))
for i, (a, b) in enumerate([((120, 190, 230), (30, 60, 110)), ((200, 140, 220), (40, 30, 90)), ((140, 220, 190), (20, 60, 70))]):
    art(f"gallery_{i}.png", a, b)

# --- seed data ---------------------------------------------------------------------------------
config.save_settings({
    "endpoints": [{"id": "demo", "name": "Demo LLM", "api_format": "openai_chat", "base_url": "http://llm.example/v1",
                   "model": "demo-model", "context_window": 128000}],
    "active_endpoint": "demo", "expand_tool_calls": False,
})

now = time.time()


def convo(title: str, age_hours: float, msgs: list[tuple[str, dict]] | None = None) -> str:
    c = store.create_conversation(title, "demo")
    for role, body in msgs or []:
        if role == "assistant" and "usage" not in body:   # fake metrics for the bar under the composer
            body = {**body, "usage": {"input": 18432, "output": 612, "cached": 16384, "reasoning": 240, "tps": 42.7, "ttft": 0.84, "seconds": 15.2}}
        store.add_message(c["id"], role, body)
    db = sqlite3.connect(TMP / "data" / "conversations.db")
    t = now - age_hours * 3600
    db.execute("UPDATE conversations SET created=?, updated=? WHERE id=?", (t, t, c["id"]))
    db.commit()
    return c["id"]


def img(ref: str, name: str) -> dict:
    return {"kind": "image", "url": "/simple/api/media?ref=" + ref.replace(":", "%3A"), "name": name}


MAIN = convo("Mountain sunset, wide wallpaper", 0.2, [
    ("user", {"text": "Make me a wide wallpaper of a mountain valley at sunset. Painterly, warm colors.", "attachments": []}),
    ("assistant", {
        "text": "", "reasoning": "The user wants a landscape wallpaper. I should check which text-to-image workflows exist, "
                "pick one that suits a painterly style, and run it at a wide aspect ratio.\nA 16:9 size around 1344x768 keeps it fast.",
        "tool_calls": [{"id": "c1", "name": "list_workflows", "args": {}}]}),
    ("tool", {"tool_call_id": "c1", "name": "list_workflows", "text": "qwen-image-text-to-image\nflux-schnell-t2i\nltx-video-t2v", "seconds": 0.1}),
    ("assistant", {"text": "", "reasoning": "", "tool_calls": [{"id": "c2", "name": "run_workflow", "args": {
        "name": "qwen-image-text-to-image", "inputs": {"prompt": "a mountain ridge overlooking a valley at sunset, painterly, warm colors", "width": 1344, "height": 768, "steps": 20}}}]}),
    ("tool", {"tool_call_id": "c2", "name": "run_workflow", "text": "Finished in 41s. Output: sunset_00001_.png",
              "display": [img(SUNSET, "sunset_00001_.png")], "seconds": 41.3}),
    ("assistant", {"text": "", "reasoning": "", "tool_calls": [{"id": "c3", "name": "display_result", "args": {"files": ["sunset_00001_.png"]}}]}),
    ("tool", {"tool_call_id": "c3", "name": "display_result", "text": "Displayed.", "present": [img(SUNSET, "sunset_00001_.png")], "seconds": 0.0}),
    ("assistant", {"text": "Here is your wallpaper. I used the **qwen-image-text-to-image** workflow at 1344×768 with 20 steps and a warm, painterly prompt.\n\nWant it moodier, with a different time of day, or as a short animated loop?",
                   "reasoning": "", "tool_calls": []}),
])
for title, age in [("Turn my photo into a watercolor", 3), ("Upscale and sharpen an old family picture", 5), ("Short video of rain on a window", 26),
                   ("Which model is best for anime?", 30), ("Product shot on white background", 52), ("Fix the hands in this render", 75),
                   ("Create a looping sci-fi hallway animation", 100), ("Install a LoRA from Hugging Face", 170), ("Batch resize my vacation photos", 240)]:
    convo(title, age)

# --- serve + capture ---------------------------------------------------------------------------
async def main() -> None:
    app = web.Application()
    rt = web.RouteTableDef()
    routes.register(rt)
    app.add_routes(rt)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]
    base = f"http://127.0.0.1:{port}/simple/"
    from playwright.async_api import async_playwright

    OUT.mkdir(exist_ok=True)
    async with async_playwright() as pw:
        kw = {"executable_path": os.environ["CHROMIUM"]} if os.environ.get("CHROMIUM") else {}
        b = await pw.chromium.launch(**kw)
        pg = await b.new_page(viewport={"width": 1280, "height": 820}, device_scale_factor=1.5)
        await pg.goto(f"{base}#{MAIN}")
        await pg.wait_for_selector(".presented img", timeout=15000)
        await pg.evaluate("document.querySelectorAll('details.think').forEach(d=>d.open=false)")
        await pg.wait_for_timeout(800)
        await pg.screenshot(path=str(OUT / "chat.png"))
        await pg.goto(base)
        await pg.wait_for_timeout(800)
        await pg.screenshot(path=str(OUT / "home.png"))
        mp = await b.new_page(viewport={"width": 390, "height": 780}, device_scale_factor=2, is_mobile=True, has_touch=True)
        await mp.goto(f"{base}#{MAIN}")
        await mp.wait_for_selector(".presented img", timeout=15000)
        await mp.evaluate("document.querySelectorAll('details.think').forEach(d=>d.open=false); document.activeElement?.blur?.()")
        await mp.wait_for_timeout(800)
        await mp.screenshot(path=str(OUT / "mobile-chat.png"))
        await mp.evaluate("document.querySelector('#sidebar').classList.add('open')")
        await mp.wait_for_timeout(500)
        await mp.screenshot(path=str(OUT / "mobile-menu.png"))
        await b.close()
    await runner.cleanup()
    print("wrote", OUT / "chat.png", OUT / "home.png")


asyncio.run(main())
