"""Two tabs (or phone + desktop). Tab A loaded the page earlier; meanwhile an endpoint (with its API key) and a preference were
saved from another tab. Merely picking another model in tab A's model drop-down used to PUT tab A's whole stale settings object,
which replaced the endpoint list and the preferences with the old ones."""
import asyncio
from harness import *

seed_settings()
CID = convo("Chat", [("user", {"text": "hi", "attachments": []}), ("assistant", {"text": "hello", "reasoning": "", "tool_calls": []})])

async def main():
    async with Env() as env:
        pg = await env.page()
        await pg.goto(f"{env.base}#{CID}"); await pg.wait_for_selector(".msg.user")
        # the other tab: adds an endpoint, changes a preference, saves
        config.save_settings({"endpoints": [EP, EP_B, {**EP, "id": "epC", "name": "Model C", "api_key": "KEY-C", "model": "model-c"}], "extra_instructions": "always answer in French"})
        async with pg.expect_response(lambda r: r.url.endswith("/settings") and r.request.method == "PUT"):
            await pg.evaluate("(() => { const s = document.querySelector('#endpoint-select'); s.value = 'epB'; s.dispatchEvent(new Event('change')); })()")
        await pg.wait_for_timeout(300)
        s = config.load_settings()
        print("after the model switch: endpoints =", [e["id"] for e in s["endpoints"]], "| active =", s["active_endpoint"], "| extra_instructions =", repr(s["extra_instructions"]))
        check("the model switch took effect", s["active_endpoint"] == "epB")
        check("the endpoint added in the other tab survives, with its API key", any(e["id"] == "epC" and e["api_key"] == "KEY-C" for e in s["endpoints"]))
        check("the preference saved in the other tab survives", s["extra_instructions"] == "always answer in French")
        env.report_errors()
asyncio.run(main()); finish()
