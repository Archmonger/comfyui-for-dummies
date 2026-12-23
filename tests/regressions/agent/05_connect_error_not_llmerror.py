"""An unreachable model endpoint must surface as LLMError (the agent's handled 'model problem' path), not as an internal error + traceback."""
import asyncio, io, contextlib, socket, sys; sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
from _prelude import *
from dummies import agent, llm, store

s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()   # a port nobody listens on
EP = {"id": "e", "api_format": "openai_chat", "base_url": f"http://127.0.0.1:{port}/v1", "model": "m", "context_window": 1000, "max_output_tokens": 100}
agent.reviewer.schedule = lambda *a: None

async def main():
    exc = None
    try:
        async for _ in llm.stream_completion(EP, [{"role": "user", "parts": [{"type": "text", "text": "hi"}]}], [], None): pass
    except Exception as e:
        exc = e
    print("stream_completion raised:", type(exc).__name__, "|", str(exc)[:90])
    check("connection failure is reported as LLMError", isinstance(exc, llm.LLMError))
    from dummies import config
    config.save_settings({**config.load_settings(), "auto_title": False, "auto_suggestions": False})
    cid = store.create_conversation()["id"]
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        rs = await agent.start_turn(cid, "hello", [], EP); await rs.task
    msg = [m for m in store.get_messages(cid) if m["role"] == "error"][0]["text"]
    print("error shown in the chat:", repr(msg[:110]))
    print("traceback printed to the server log:", "Traceback" in err.getvalue())
    check("chat error is not labelled 'Internal error'", not msg.startswith("Internal error"))
    check("no traceback is dumped for an unreachable model server", "Traceback" not in err.getvalue())
asyncio.run(main()); finish()
