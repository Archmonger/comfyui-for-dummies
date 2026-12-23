"""New chat, attach a file, press Send without typing any text (the composer allows this: "!text && !pending.length" is the
only guard). The request fails with HTTP 500 and nothing starts; the message was nevertheless stored, so every retry adds
another copy. Root cause is in the backend (dummies/agent.py:381 uses an undefined name `atts` to title the chat), reached
only through this UI flow."""
import asyncio
from harness import *

seed_settings(); fake_agent()
ROUNDS.append([("text", "Nice file.")]); ROUNDS.append([("text", "Nice file.")])

async def main():
    async with Env() as env:
        pg = await env.page()
        await pg.goto(env.base); await pg.wait_for_selector("#empty")
        await pg.set_input_files("#file-input", files=[{"name": "photo.txt", "mimeType": "text/plain", "buffer": b"hello"}])
        await pg.wait_for_selector("#attach-preview .att:not(.uploading)")
        async with pg.expect_response(lambda r: r.url.endswith("/messages")) as ri:
            await pg.click("#send-btn")
        r = await ri.value; print("POST .../messages ->", r.status)
        await pg.wait_for_timeout(800)
        print("error bubbles:", await pg.eval_on_selector_all(".msg.error", "e => e.map(x => x.innerText)"), "| assistant bubbles:", await pg.eval_on_selector_all(".msg.assistant .bubble", "e => e.map(x => x.innerText)"))
        check("an attachment-only first message is accepted and answered", r.status == 202 and await pg.query_selector(".msg.assistant .bubble") is not None, f"HTTP {r.status}")
        cid = (await pg.evaluate("location.hash")).lstrip("#")
        users = [m for m in store.get_messages(cid) if m["role"] == "user"]
        left = await pg.eval_on_selector_all("#attach-preview .att .name", "e => e.map(x => x.textContent)")
        print("user messages stored:", len(users), "| files left in the composer:", left, "| chat title:", store.get_conversation(cid)["title"])
        check("the message is stored once and the composer is cleared", len(users) == 1 and left == [], f"{len(users)} stored, composer holds {left}")
        env.report_errors(allow=("500",))
asyncio.run(main()); finish()
