"""Settings > Models > "Fetch list": after a successful fetch the status line must say how many models were found.
Bug: static/app.js:940 - the assignment is swallowed by a `//` comment, so the status stays "Fetching models..." forever."""
import asyncio
from harness import *

seed_settings()
async def list_models(ep): return [{"id": "alpha"}, {"id": "beta"}, {"id": "gamma"}]
llm.list_models = list_models   # the endpoint itself is fake: only the HTTP call to the model server is replaced

async def main():
    async with Env() as env:
        pg = await env.page()
        await pg.goto(env.base); await pg.click("#open-settings"); await pg.wait_for_selector("#fetch-models")
        async with pg.expect_response(lambda r: "endpoint-models" in r.url) as ri:
            await pg.click("#fetch-models")
        resp = await ri.value
        print("POST /endpoint-models ->", resp.status, await resp.text())
        await pg.wait_for_timeout(700)
        status = await pg.text_content("#settings-status")
        print("status line after the fetch finished:", repr(status))
        check("status reports the fetched models (e.g. '3 models found.')", "3" in status and "Fetching" not in status, f"got {status!r}")
        # the list itself did arrive: the combo offers the models
        await pg.click("[data-k=model]")
        print("model suggestions offered:", await pg.eval_on_selector_all(".dd-menu .dd-item", "els => els.map(e => e.textContent)"))
        env.report_errors()
asyncio.run(main()); finish()
