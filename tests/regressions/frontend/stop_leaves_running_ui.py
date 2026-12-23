"""Pressing Stop: the run ends ('Stopped.'), but the live UI keeps showing unfinished work as in progress:
 a) the tool call that was running keeps its "running…" status (the backend stores it as "(cancelled by user)" but emits no
    tool_result event, and nothing in handleEvent 'error'/'done' settles open tool cards);
 b) a tool call that had not started yet shows "running…" forever, even after a reload (no tool message exists for it);
 c) a reply stopped mid-sentence keeps its blinking typing cursor (no assistant_end arrives)."""
import asyncio
from harness import *

seed_settings(); fake_agent()
TOOLS = "() => [...document.querySelectorAll('#messages details.tool')].map(d => d.querySelector('.tname').textContent + ':' + d.querySelector('.st').textContent + (d.querySelector('.progressbar, .progress-label') ? ' (progress area still present)' : ''))"

async def main():
    async with Env() as env:
        pg = await env.page()
        # ---- a + b: stop while the first of two tool calls is running
        TOOL_GATE[1] = asyncio.Event()
        ROUNDS.append([("call", "c1", {"n": 1}), ("call", "c2", {"n": 2})])
        cid = convo("Stop during tools"); cid2 = convo("Stop during text")   # both exist before the page loads
        await pg.goto(f"{env.base}#{cid}"); await pg.wait_for_selector("#empty")
        await pg.fill("#input", "run two tools"); await pg.press("#input", "Enter")
        await pg.wait_for_function("document.querySelectorAll('details.tool').length === 2")
        await pg.click("#send-btn")   # Stop
        await wait_idle(pg); await pg.wait_for_selector(".msg.error")
        print("error bubble:", await pg.text_content(".msg.error"))
        live = await pg.evaluate(TOOLS); print("tool cards right after Stop (live):", live)
        print("persisted:", [(m["role"], m.get("text", "")[:24], m.get("is_error")) for m in store.get_messages(cid)])
        check("a) after Stop no tool card still says 'running…' (live)", not any("running" in x for x in live), str(live))
        await pg.reload(); await pg.wait_for_selector(".msg.error"); await pg.wait_for_timeout(300)
        again = await pg.evaluate(TOOLS); print("tool cards after reload:", again)
        check("b) after reload no tool card of the stopped run says 'running…'", not any("running" in x for x in again), str(again))
        check("live view and reloaded view agree", live == again)
        # ---- c: stop mid-sentence
        ROUNDS.clear(); ROUNDS.append([("text", "This sentence is cut "), ("wait", asyncio.Event())])
        await pg.goto(env.base); await pg.goto(f"{env.base}#{cid2}"); await pg.reload(); await pg.wait_for_selector("#empty")
        await pg.fill("#input", "write"); await pg.press("#input", "Enter")
        await pg.wait_for_function("[...document.querySelectorAll('.bubble')].some(b => b.innerText.includes('cut'))")
        await pg.click("#send-btn"); await wait_idle(pg); await pg.wait_for_selector(".msg.error"); await pg.wait_for_timeout(400)
        n = await pg.evaluate("document.querySelectorAll('#messages .bubble.cursor').length")
        print("bubbles still showing the typing cursor after the run ended:", n, "| send button title:", await pg.get_attribute("#send-btn", "title"))
        check("c) no typing cursor remains once the run has ended", n == 0, f"{n} bubble(s) with class 'cursor'")
        final = await pg.evaluate("document.querySelectorAll('#messages .msg.assistant.final').length")
        env.report_errors()
asyncio.run(main()); finish()
