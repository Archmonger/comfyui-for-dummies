"""Chat A is streaming a reply. The user clicks another chat in the sidebar whose load fails (here: it was deleted from another
tab/device a moment ago, so GET returns 404; any failed request does the same). openConv() has already bumped
state.streamToken before the request, which silently ends A's stream loop, and then throws: the page stays on chat A with the
Stop button showing, but no further output of A is ever painted and the composer never returns to "Send"."""
import asyncio
from harness import *

seed_settings(); fake_agent()
A = convo("Chat A"); B = convo("Chat B", [("user", {"text": "old", "attachments": []})])
gate = asyncio.Event()
ROUNDS.append([("text", "Part one. "), ("wait", gate), ("text", "Part two.")])

async def main():
    async with Env() as env:
        pg = await env.page()
        await pg.goto(f"{env.base}#{A}"); await pg.wait_for_selector("#empty")
        await pg.fill("#input", "go"); await pg.press("#input", "Enter")
        await pg.wait_for_function("[...document.querySelectorAll('.bubble')].some(b => b.innerText.includes('Part one'))")
        store.delete_conversation(B)                      # what "Delete" in another tab does
        await pg.click("#conv-list .conv:has-text('Chat B')"); await pg.wait_for_timeout(500)
        print("after clicking the vanished chat: still showing", repr(await pg.evaluate("location.hash")), "| send button:", await pg.get_attribute("#send-btn", "title"))
        gate.set(); await asyncio.sleep(1.5)              # the run finishes on the server
        print("server: chat A running =", agent.is_running(A), "| stored reply =", [m["text"] for m in store.get_messages(A) if m["role"] == "assistant"])
        await pg.wait_for_timeout(1500)
        shown = await pg.eval_on_selector_all(".msg.assistant .bubble", "e => e.map(x => x.innerText)")
        btn = await pg.get_attribute("#send-btn", "title")
        print("page: reply shown =", shown, "| send button:", btn)
        check("the rest of chat A's reply is shown", any("Part two" in s for s in shown), f"shown: {shown}")
        check("the composer returns to 'Send' when the run is over", btn == "Send", f"button still says {btn!r}")
        errs = env.report_errors(allow=("404",))
        check("no uncaught exception from the click", not errs, str(errs))
asyncio.run(main()); finish()
