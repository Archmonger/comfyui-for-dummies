"""Drafts are per chat ("one per conversation"), but files attached to the unsent draft are not: after attaching a file in
chat A and switching to chat B, A's text stays with A while A's file sits in B's composer and is sent with B's next message
(and A's draft has lost it)."""
import asyncio
from harness import *

seed_settings(); fake_agent()
A = convo("Chat A", [("user", {"text": "first question", "attachments": []}), ("assistant", {"text": "first answer", "reasoning": "", "tool_calls": []})])
B = convo("Chat B", [("user", {"text": "other chat", "attachments": []}), ("assistant", {"text": "ok", "reasoning": "", "tool_calls": []})])
names = "e => e.map(x => x.textContent)"

async def main():
    async with Env() as env:
        pg = await env.page()
        await pg.goto(f"{env.base}#{A}"); await pg.wait_for_selector(".msg.assistant .bubble")
        await pg.click("#input"); await pg.keyboard.type("look at this file")
        await pg.set_input_files("#file-input", files=[{"name": "private-for-A.txt", "mimeType": "text/plain", "buffer": b"secret"}])
        await pg.wait_for_selector("#attach-preview .att:not(.uploading)"); await pg.wait_for_timeout(500)
        await pg.click("#conv-list .conv:has-text('Chat B')"); await pg.wait_for_function("document.querySelector('.msg.user .bubble')?.innerText.includes('other chat')")
        inB = await pg.eval_on_selector_all("#attach-preview .att .name", names)
        print("Chat B composer after switching: text =", repr(await pg.input_value("#input")), "| attachments =", inB)
        check("chat B's composer does not hold chat A's attachment", inB == [], f"B shows {inB}")
        ROUNDS.append([("text", "ok")])
        await pg.click("#input"); await pg.keyboard.type("unrelated message for B"); await pg.press("#input", "Enter"); await wait_idle(pg)
        sent = [[a["name"] for a in m.get("attachments") or []] for m in store.get_messages(B) if m["role"] == "user"][-1]
        print("attachments stored on the message just sent in chat B:", sent)
        check("the message sent in chat B carries no file from chat A", sent == [], f"sent with {sent}")
        await pg.click("#conv-list .conv:has-text('Chat A')"); await pg.wait_for_function("document.querySelector('.msg.user .bubble')?.innerText.includes('first question')")
        backA = await pg.eval_on_selector_all("#attach-preview .att .name", names)
        print("back in Chat A: text =", repr(await pg.input_value("#input")), "| attachments =", backA)
        check("chat A's draft still has its attachment", backA == ["private-for-A.txt"], f"A shows {backA}")
        env.report_errors()
asyncio.run(main()); finish()
