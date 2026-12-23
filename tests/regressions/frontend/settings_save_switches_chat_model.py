"""Each chat remembers its own model. Saving Settings (without touching the model list) must not change the model of the open chat.
Bug: openConv() selects the chat's model in #endpoint-select but leaves settings.active_endpoint alone; openSettings() starts on
the tab of active_endpoint and Save writes active_endpoint = that tab, then loadSettings() rebuilds the selector from it."""
import asyncio
from harness import *

seed_settings()
CID = convo("Chat on model B", [("user", {"text": "hi", "attachments": []}), ("assistant", {"text": "hello", "reasoning": "", "tool_calls": []})], endpoint="epB")
fake_agent()
seen_ep = []
_orig = agent.start_turn
async def spy(conv_id, text, atts, endpoint):
    seen_ep.append(endpoint["id"]); return await _orig(conv_id, text, atts, endpoint)
agent.start_turn = spy

async def main():
    async with Env() as env:
        pg = await env.page()
        await pg.goto(f"{env.base}#{CID}"); await pg.wait_for_selector(".msg.user")
        before = await pg.eval_on_selector("#endpoint-select", "s => s.value")
        print("model selected for this chat after opening it:", before, "| button shows:", await pg.text_content(".dd-btn.dd-inline span"))
        check("precondition: the chat opens on its own model (epB)", before == "epB")
        await pg.click("#open-settings"); await pg.wait_for_selector("#settings-save")
        await pg.click("#set-nav button[data-sec]:nth-child(2)")   # look at another settings section, change nothing about models
        await pg.click("#settings-save")
        await pg.wait_for_function("!document.querySelector('#settings-dialog').open")
        after = await pg.eval_on_selector("#endpoint-select", "s => s.value")
        print("model selected after Settings > Save:", after, "| button shows:", await pg.text_content(".dd-btn.dd-inline span"))
        check("saving settings keeps the open chat on its model", after == "epB", f"selector went {before} -> {after}")
        ROUNDS.append([("text", "ok")])
        await pg.fill("#input", "next message"); await pg.press("#input", "Enter"); await wait_idle(pg)
        print("endpoint the next message was sent to:", seen_ep, "| conversation.endpoint_id now:", store.get_conversation(CID)["endpoint_id"])
        check("the next message still goes to the chat's model", seen_ep == ["epB"], f"sent to {seen_ep}")
        env.report_errors()
asyncio.run(main()); finish()
