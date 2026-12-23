"""Library filter box: the backend matches every space-separated word, so "red car" is a valid query. But 300 ms after each
keystroke openGallery() writes the TRIMMED stored filter back into the box, so a space typed before a short pause is deleted
under the user's hands: typing "red", space, (pause), "car" leaves "redcar" and finds nothing."""
import asyncio
from harness import *
from PIL import Image

seed_settings()
for n in ("red car.png", "blue car.png", "red bus.png"):
    Image.new("RGB", (8, 8), "red").save(TMP / "output" / n)

async def main():
    async with Env() as env:
        pg = await env.page()
        await pg.goto(env.base); await pg.click("[data-gal=image]"); await pg.wait_for_selector(".gal-card")
        print("items before filtering:", await pg.eval_on_selector_all(".gal-cap", "e => e.map(x => x.textContent)"))
        await pg.click("#gal-q")
        await pg.keyboard.type("red", delay=40); await pg.keyboard.type(" ")
        await pg.wait_for_timeout(900)            # a normal thinking pause between two words
        print("box after typing 'red' + space and pausing:", repr(await pg.input_value("#gal-q")))
        await pg.keyboard.type("car", delay=40); await pg.wait_for_timeout(900)
        val = await pg.input_value("#gal-q")
        shown = await pg.eval_on_selector_all(".gal-cap", "e => e.map(x => x.textContent)")
        print("box after then typing 'car':", repr(val), "| items shown:", shown, "| empty note:", await pg.eval_on_selector_all(".gal-empty", "e => e.map(x => x.textContent)"))
        check("the filter box holds what was typed ('red car')", val == "red car", f"got {val!r}")
        check("the two-word filter finds 'red car.png'", shown == ["red car.png"], f"got {shown}")
        env.report_errors()
asyncio.run(main()); finish()
