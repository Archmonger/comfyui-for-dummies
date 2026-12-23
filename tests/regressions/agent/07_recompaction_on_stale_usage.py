"""After a compaction, token accounting must reflect the now-small context. If the round right after the compaction is stopped or
fails (no new assistant message with usage), the next turn re-reads the PRE-compaction usage and compacts again."""
import asyncio, sys; sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
from _prelude import *
from dummies import agent, store, titles

EP = {"id": "e", "api_format": "openai_chat", "base_url": "http://x", "model": "m", "context_window": 100000, "max_output_tokens": 100}
n = 0
async def summary(ep, system, user, max_tokens=400):
    global n; n += 1; return f"summary #{n}"
titles._complete = summary

async def main():
    cid = store.create_conversation()["id"]
    for i in range(20):
        store.add_message(cid, "user", {"text": f"q{i}", "attachments": []})
        store.add_message(cid, "assistant", {"text": f"a{i}", "tool_calls": [], "usage": {"input": 85000, "output": 100}})   # server-reported: 85 % of the window
    store.add_message(cid, "user", {"text": "next", "attachments": []})
    rs = agent.RunState(cid)
    await agent.maybe_compact(rs, EP, store.get_messages(cid), 0.8, keep=15)
    check("setup: first compaction happened", n == 1)
    # the round after the compaction is stopped by the user (what _run writes on Stop), then they send another message
    store.add_message(cid, "error", {"text": "Stopped."})
    store.add_message(cid, "user", {"text": "try again", "attachments": []})
    hist = store.get_messages(cid)
    _, live = agent._split_summary(hist)
    est = sum(agent._est_tokens(m) for m in live)
    print(f"live messages now: {len(live)}, roughly {est} tokens of a {EP['context_window']} window ({100 * est // EP['context_window']} %); threshold is 80 %")
    rs2 = agent.RunState(cid)
    await agent.maybe_compact(rs2, EP, hist, 0.8, keep=15)
    sums = [m for m in store.get_messages(cid) if m["role"] == "summary"]
    print("summaries stored:", [(s["text"], "upto", s["upto"]) for s in sums], "| extra summary requests:", n - 1)
    check("no second compaction while the context is nearly empty", n == 1)
asyncio.run(main()); finish()
