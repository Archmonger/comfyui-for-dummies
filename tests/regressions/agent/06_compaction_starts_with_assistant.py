"""After context compaction in the middle of a tool loop, the message list sent to the model must still start with a user turn
(Anthropic: 'first message must use the "user" role'; Mistral/Gemma-style chat templates also reject assistant-first)."""
import asyncio, sys; sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
from _prelude import *
from dummies import agent, llm, store, titles

EP = {"id": "e", "api_format": "anthropic", "base_url": "http://x", "model": "m", "context_window": 2000, "max_output_tokens": 100}
async def summary(ep, system, user, max_tokens=400): return "User wants cat pictures; workflow cat.json was built."
titles._complete = summary

async def main():
    cid = store.create_conversation()["id"]
    store.add_message(cid, "user", {"text": "make me a cat picture", "attachments": []})
    for i in range(12):                                   # an ordinary long tool loop: assistant(tool_call) -> tool result, repeated
        store.add_message(cid, "assistant", {"text": "", "tool_calls": [{"id": f"c{i}", "name": "search_nodes", "args": {"q": "x" * 300}}],
                                             "usage": {"input": 1500 + i, "output": 50}})
        store.add_message(cid, "tool", {"tool_call_id": f"c{i}", "name": "search_nodes", "text": "result " + "y" * 300})
    rs = agent.RunState(cid)
    hist = await agent.maybe_compact(rs, EP, store.get_messages(cid), 0.8, keep=15)   # defaults: threshold 80 %, keep 15
    check("setup: compaction happened", any(m["role"] == "summary" for m in hist))
    msgs = await agent.prepare(hist, EP, cid)
    print("neutral roles after compaction:", [m["role"] for m in msgs][:6], "...")
    for fmt, build in (("anthropic", lambda: llm._anthropic_messages(msgs)[1]), ("openai_chat", lambda: [m for m in llm._chat_messages(msgs) if m["role"] != "system"])):
        out = build()
        print(f"{fmt}: first non-system role = {out[0]['role']!r}; user turns before the first assistant turn = {sum(1 for m in out[:1] if m['role'] == 'user')}")
        check(f"{fmt}: conversation sent after compaction starts with a user turn", out[0]["role"] == "user")
asyncio.run(main()); finish()
