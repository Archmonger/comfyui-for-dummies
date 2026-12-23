"""A model that thinks inline (<think>…) and is cut off by the 60-token title limit must not produce the title '<think>'."""
import asyncio, sys; sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
from _prelude import *
from dummies import titles, store, agent

EP = {"id": "e", "api_format": "openai_chat", "base_url": "http://x", "model": "m", "context_window": 1000, "max_output_tokens": 100}
seen_max = []
async def stream(ep, msgs, specs, max_tokens):
    seen_max.append(max_tokens)
    # what an inline-thinking model returns when max_tokens stops it before </think>
    for d in ["<think>", "\nOkay, the user wants a picture of a cat wearing a hat. A short title could be"]:
        yield {"type": "text", "delta": d}
titles.stream_completion = stream

async def main():
    # control: closed think block is stripped
    async def closed(ep, msgs, specs, max_tokens):
        yield {"type": "text", "delta": "<think>hmm</think>Cat In A Hat"}
    titles.stream_completion = closed
    cid = store.create_conversation()["id"]
    store.add_message(cid, "user", {"text": "a cat wearing a hat", "attachments": []})
    check("control: closed <think> block is stripped", await titles.generate_title(cid, EP) == "Cat In A Hat")
    titles.stream_completion = stream
    t = await titles.generate_title(cid, EP)
    print("max_tokens requested for the title:", seen_max, "| generate_title returned:", repr(t))
    check("truncated thinking never becomes the title", t is None or "<think>" not in t)
    store.rename_conversation(cid, "a cat wearing a hat")
    await titles.auto_title(cid, EP)
    print("chat title after auto_title:", repr(store.get_conversation(cid)["title"]))
    check("auto_title keeps the provisional title", store.get_conversation(cid)["title"] == "a cat wearing a hat")
    # same helper feeds context compaction: the summary stored for the model is the raw truncated thinking
    async def limits(ep): return ep
    cid2 = store.create_conversation()["id"]
    for i in range(10):
        store.add_message(cid2, "user", {"text": "q%d " % i + "x" * 600, "attachments": []})
        store.add_message(cid2, "assistant", {"text": "a%d " % i + "y" * 600, "tool_calls": []})
    rs = agent.RunState(cid2)
    await agent.maybe_compact(rs, EP, store.get_messages(cid2), 0.5, keep=4)
    s = [m for m in store.get_messages(cid2) if m["role"] == "summary"]
    print("stored compaction summary:", repr(s[0]["text"][:70]) if s else None)
    check("compaction does not store unterminated <think> text as the summary", not s or "<think>" not in s[0]["text"])
asyncio.run(main()); finish()
