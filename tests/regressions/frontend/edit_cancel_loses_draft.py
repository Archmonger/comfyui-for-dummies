"""An unsent draft (text + attached files) sits in the composer. The user clicks Edit on an earlier message and then cancels
with Escape. cancelEdit() blanks the composer instead of giving the draft back; the saved draft is then deleted from
localStorage by the next saveDraft() (switching chats, hiding the tab), and the uploaded attachment is gone as well."""
import asyncio
from harness import *

seed_settings(); fake_agent()
A = convo("Chat A", [("user", {"text": "first question", "attachments": []}), ("assistant", {"text": "first answer", "reasoning": "", "tool_calls": []})])
B = convo("Chat B", [("user", {"text": "other chat", "attachments": []}), ("assistant", {"text": "ok", "reasoning": "", "tool_calls": []})])
DRAFT = "a long reply I have not sent yet"

async def main():
    async with Env() as env:
        pg = await env.page()
        await pg.goto(f"{env.base}#{A}"); await pg.wait_for_selector(".msg.assistant .bubble")
        await pg.click("#input"); await pg.keyboard.type(DRAFT)
        await pg.set_input_files("#file-input", files=[{"name": "notes.txt", "mimeType": "text/plain", "buffer": b"hello"}])
        await pg.wait_for_selector("#attach-preview .att:not(.uploading)"); await pg.wait_for_timeout(600)
        stored = lambda: pg.evaluate(f"localStorage.getItem('fd.draft.{A}')")
        print("before Edit: composer =", repr(await pg.input_value("#input")), "| attachments =", await pg.eval_on_selector_all("#attach-preview .att .name", "e => e.map(x => x.textContent)"), "| stored draft =", repr(await stored()))
        await pg.evaluate("document.querySelector('#messages .msg.user .msg-actions button[title=Edit]').click()")
        print("in edit mode: composer =", repr(await pg.input_value("#input")))
        await pg.press("#input", "Escape")
        val = await pg.input_value("#input"); atts = await pg.eval_on_selector_all("#attach-preview .att .name", "e => e.map(x => x.textContent)")
        print("after Escape: composer =", repr(val), "| attachments =", atts, "| stored draft =", repr(await stored()))
        check("cancelling the edit gives the unsent text back", val == DRAFT, f"composer is {val!r}")
        check("cancelling the edit keeps the attached file", atts == ["notes.txt"], f"attachments: {atts}")
        await pg.click(f"#conv-list .conv:has-text('Chat B')"); await pg.wait_for_function("document.querySelector('.msg.user .bubble')?.innerText.includes('other chat')")
        await pg.click(f"#conv-list .conv:has-text('Chat A')"); await pg.wait_for_function("document.querySelector('.msg.user .bubble')?.innerText.includes('first question')")
        val2 = await pg.input_value("#input")
        print("after visiting Chat B and coming back: composer =", repr(val2), "| stored draft =", repr(await stored()))
        check("the draft survives (still stored for this chat)", val2 == DRAFT, f"composer is {val2!r}, stored {await stored()!r}")
        env.report_errors()
asyncio.run(main()); finish()
