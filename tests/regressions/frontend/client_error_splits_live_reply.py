"""While the assistant is working, any client-side error bubble (failed upload, failed fork, a refused edit, a failed queue
action...) goes through handleEvent({type:"error"}), which sets state.cur = null. The live stream then paints the REST of the
same reply into a brand-new message: the answer is split in two around the error, and a tool call that was running never gets
its result (its card says "running…" until the page is reloaded). After a reload the same conversation looks different."""
import asyncio
from harness import *

seed_settings(); fake_agent()
CID = convo("Chat", [("user", {"text": "first question", "attachments": []}), ("assistant", {"text": "first answer", "reasoning": "", "tool_calls": []})])
g_text, g_tool = asyncio.Event(), asyncio.Event()
TOOL_GATE[1] = g_tool
ROUNDS.append([("text", "Hello "), ("wait", g_text), ("text", "world."), ("call", "c1", {"n": 1})])
ROUNDS.append([("text", "All done.")])
SNAP = """() => [...document.querySelectorAll('#messages > .msg')].slice(2).map(m => m.classList.contains('user') ? 'USER[' + m.querySelector('.bubble').innerText + ']'
  : m.classList.contains('error') ? 'ERROR[' + m.innerText.trim() + ']'
  : 'ASSISTANT[' + [...m.children].filter(c => !c.classList.contains('msg-actions')).map(c => c.classList.contains('bubble') ? 'text:' + c.innerText.trim() : c.classList.contains('tool') ? 'tool:' + c.querySelector('.st').textContent : c.className).join(' | ') + ']')"""

async def refused_edit(pg):
    """Edit the first message and send it while the run is active: the server answers 409 and the UI shows an error bubble."""
    await pg.evaluate("document.querySelector('#messages .msg.user .msg-actions button[title=Edit]').click()")
    async with pg.expect_response(lambda r: r.url.endswith("/messages")) as ri:
        await pg.press("#input", "Enter")
    r = await ri.value; print("   edit while running ->", r.status, await r.text())
    await pg.keyboard.press("Escape")

async def main():
    async with Env() as env:
        pg = await env.page()
        await pg.goto(f"{env.base}#{CID}"); await pg.wait_for_selector(".msg.assistant .bubble")
        await pg.fill("#input", "second question"); await pg.press("#input", "Enter")
        await pg.wait_for_function("[...document.querySelectorAll('.bubble')].some(b => b.innerText.includes('Hello'))")
        print("1) reply is streaming ('Hello '); the user triggers a client-side error:")
        await refused_edit(pg)
        g_text.set()
        await pg.wait_for_selector("details.tool >> text=running")
        print("2) tool call c1 is running; another client-side error:")
        await refused_edit(pg)
        g_tool.set(); await wait_idle(pg); await pg.wait_for_timeout(300)
        live = await pg.evaluate(SNAP)
        print("LIVE   :", *live, sep="\n   ")
        await pg.reload(); await pg.wait_for_selector(".msg.assistant .bubble"); await pg.wait_for_timeout(300)
        again = await pg.evaluate(SNAP)
        print("RELOAD :", *again, sep="\n   ")
        text_bubbles = [x for x in live if x.startswith("ASSISTANT") and "text:Hello" in x]
        check("the streamed sentence 'Hello world.' stays in one bubble", any("text:Hello world." in x for x in live), f"live bubbles: {text_bubbles}")
        check("the tool card received its result (not 'running…' after the run ended)", not any("tool:running" in x for x in live))
        check("no empty assistant message was created", "ASSISTANT[]" not in live)
        strip = lambda xs: [x for x in xs if not x.startswith("ERROR[The assistant is still working")]   # the client-only error bubbles are not persisted
        check("live view matches the reloaded conversation (ignoring the transient error bubbles)", strip(live) == strip(again))
        env.report_errors(allow=("409",))
asyncio.run(main()); finish()
