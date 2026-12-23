"""OpenAI-chat stream with two parallel tool calls whose deltas carry distinct ids but no usable `index`
(Gemini's OpenAI-compatible endpoint and several proxies do this: index missing or 0 for every call)."""
import asyncio, json, sys; sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
from _prelude import *
from aiohttp import web
from dummies import llm

def chunk(tc): return {"choices": [{"index": 0, "delta": {"role": "assistant", "tool_calls": [tc]}}]}
STREAMS = {
  "noindex": [chunk({"id": "call_A", "type": "function", "function": {"name": "list_models", "arguments": "{\"kind\": \"checkpoints\"}"}}),
              chunk({"id": "call_B", "type": "function", "function": {"name": "list_workflows", "arguments": "{}"}})],
  "index0":  [chunk({"index": 0, "id": "call_A", "type": "function", "function": {"name": "list_models", "arguments": "{\"kind\": \"checkpoints\"}"}}),
              chunk({"index": 0, "id": "call_B", "type": "function", "function": {"name": "list_workflows", "arguments": "{}"}})],
  "control": [chunk({"index": 0, "id": "call_A", "type": "function", "function": {"name": "list_models", "arguments": "{\"kind\": \"checkpoints\"}"}}),
              chunk({"index": 1, "id": "call_B", "type": "function", "function": {"name": "list_workflows", "arguments": "{}"}})],
}
async def handler(request):
    resp = web.StreamResponse(headers={"Content-Type": "text/event-stream"}); await resp.prepare(request)
    for c in STREAMS[request.match_info["k"]]:
        await resp.write(b"data: " + json.dumps(c).encode() + b"\n\n")
    await resp.write(b"data: [DONE]\n\n"); return resp

async def main():
    app = web.Application(); app.router.add_post("/{k}/chat/completions", handler)
    runner = web.AppRunner(app); await runner.setup(); site = web.TCPSite(runner, "127.0.0.1", 0); await site.start()
    port = site._server.sockets[0].getsockname()[1]
    for k in ("control", "noindex", "index0"):
        ep = {"id": "e", "api_format": "openai_chat", "base_url": f"http://127.0.0.1:{port}/{k}", "model": "m"}
        calls = [ev async for ev in llm.stream_completion(ep, [{"role": "user", "parts": [{"type": "text", "text": "hi"}]}], [], None) if ev["type"] == "tool_call"]
        print(k, "->", [(c["id"], c["name"], c["args"]) for c in calls])
        check(f"{k}: two distinct tool calls are returned intact",
              [(c["name"], c["args"]) for c in calls] == [("list_models", {"kind": "checkpoints"}), ("list_workflows", {})])
    await runner.cleanup()
asyncio.run(main()); finish()
