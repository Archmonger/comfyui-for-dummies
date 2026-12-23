"""First message of a new chat with only an attachment (no text): start_turn must start a run, not crash."""
import asyncio, sys; sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
from _prelude import *
from dummies import agent, store, tools

EP = {"id": "e", "api_format": "openai_chat", "base_url": "http://x", "model": "m", "context_window": 1000, "max_output_tokens": 100}
async def limits(ep): return ep
async def stream(ep, msgs, specs, max_tokens):
    yield {"type": "text", "delta": "nice picture"}
agent.with_limits = limits; agent.stream_completion = stream
agent.reviewer.schedule = lambda *a: None
from dummies import config
config.save_settings({**config.load_settings(), "auto_title": False, "auto_suggestions": False})

async def main():
    cid = store.create_conversation()["id"]
    att = store.add_attachment(None, "cat.txt", b"hello")          # what POST /simple/api/uploads does
    exc = None
    try:
        rs = await agent.start_turn(cid, "", [att["id"]], EP)      # what POST .../messages does with text="" + attachments
        await rs.task
    except Exception as e:
        exc = e
    print("start_turn raised:", repr(exc))
    msgs = store.get_messages(cid)
    print("persisted roles:", [m["role"] for m in msgs], "| title:", store.get_conversation(cid)["title"], "| run registered:", cid in agent.RUNS)
    check("attachment-only first message does not raise", exc is None)
    check("a run was started for it", cid in agent.RUNS)
    check("the assistant answered", any(m["role"] == "assistant" for m in msgs))
    check("provisional title taken from the attachment name", store.get_conversation(cid)["title"] == "cat.txt")
asyncio.run(main()); finish()
