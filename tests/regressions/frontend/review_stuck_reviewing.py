"""A background memory review that is still running when the chat is opened and finishes before the first 4 s poll is never
refreshed: the poll's first pass only records a baseline signature (state.reviewSig === undefined), and that baseline already
is the finished state, so the card painted by openConv() stays on "reviewing…" for as long as the chat stays open."""
import asyncio
from harness import *

seed_settings()
CID = convo("Chat", [("user", {"text": "hi", "attachments": []}), ("assistant", {"text": "hello", "reasoning": "", "tool_calls": []})])
body = {"status": "running", "model": "model-a", "memories_seen": 0, "steps": [], "actions": []}
MID = store.add_message(CID, "review", body)

async def main():
    async with Env() as env:
        pg = await env.page()
        await pg.goto(f"{env.base}#{CID}"); await pg.wait_for_selector("details.review")
        print("card when the chat opens:", repr(await pg.text_content("details.review .st")))
        await pg.wait_for_timeout(1000)
        store.update_message(MID, {**body, "status": "done", "seconds": 2.0, "steps": [{"text": "nothing to save", "calls": []}]})   # what reviewer.py writes when it finishes
        print("server now says:", [m["status"] for m in store.get_messages(CID) if m["role"] == "review"])
        await pg.wait_for_timeout(13000)   # three poll intervals
        st = await pg.text_content("details.review .st")
        print("card 13 s later:", repr(st))
        check("the review card leaves 'reviewing…' once the review is done", "reviewing" not in st, f"still {st!r}")
        env.report_errors()
asyncio.run(main()); finish()
