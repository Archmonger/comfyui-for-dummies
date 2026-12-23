import asyncio, os, sys, tempfile, types, json
from pathlib import Path
REPO = str(__import__("pathlib").Path(__file__).resolve().parents[3])
TMP = Path(tempfile.mkdtemp(prefix="dummies-regress-"))
for d in ("input", "output", "temp", "user"):
    (TMP / d).mkdir()
fp = types.ModuleType("folder_paths")
fp.get_input_directory = lambda: str(TMP / "input"); fp.get_output_directory = lambda: str(TMP / "output")
fp.get_temp_directory = lambda: str(TMP / "temp"); fp.get_user_directory = lambda: str(TMP / "user"); fp.base_path = str(TMP)
sys.modules["folder_paths"] = fp
os.environ["COMFYUI_DUMMIES_DATA"] = str(TMP / "data")
sys.path.insert(0, REPO)
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from dummies import agent, config, memories, routes, store, tools
fails = []
def check(n, ok):
    print(("PASS " if ok else "FAIL ") + n); ok or fails.append(n)
def make_app():
    app = web.Application(); r = web.RouteTableDef(); routes.register(r); app.add_routes(r); return app
def finish():
    print("ALL OK" if not fails else f"FAILED: {fails}"); sys.exit(1 if fails else 0)
"""A stream client that stops reading without closing its TCP connection (phone asleep / walked out of Wi-Fi range) can freeze
the whole run: routes.stream writes the 15 s keepalive with `await resp.write(...)` INSIDE `async with rs.cond`. When that write
has to wait for the stalled socket (aiohttp drains once 64 KiB were written since the last drain), the handler sleeps while
holding the condition lock, so RunState.emit() - and with it the agent run, Stop, and Delete - block forever.
The test only uses a real socket that never reads; it watches the server-side transport to time the last data write."""
import socket
LIMIT = 0x10000     # aiohttp StreamWriter.write drains once more than this many bytes were written since the last drain
q = None
async def fake_limits(ep): return ep
async def fake_stream(ep, msgs, specs, max_tokens):
    while True:
        d = await q.get()
        if d is None: return
        yield {"type": "text", "delta": d}
agent.with_limits = fake_limits; agent.stream_completion = fake_stream
agent.reviewer.schedule = lambda *a: None; agent.hardware.prompt_block = lambda: ""
captured = {}
@web.middleware
async def spy(request, handler):       # test-side observation only: remember the stream request so we can read its transport counters
    if request.path.endswith("/stream"): captured["req"] = request
    return await handler(request)
async def main():
    global q
    q = asyncio.Queue()
    config.save_settings({"endpoints": [{"id": "e1", "name": "n", "base_url": "http://127.0.0.1:9/v1", "api_key": "k", "model": "m"}],
                          "auto_title": False, "auto_suggestions": False, "auto_review_memories": False})
    app = web.Application(middlewares=[spy]); r = web.RouteTableDef(); routes.register(r); app.add_routes(r)
    async with TestClient(TestServer(app)) as c:
        cid = (await (await c.post("/simple/api/conversations", json={})).json())["id"]
        await c.post(f"/simple/api/conversations/{cid}/messages", json={"text": "hi", "attachments": [], "endpoint_id": "e1"})
        rs = agent.RUNS[cid]
        s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096); s.connect((c.host, c.port))
        s.sendall(f"GET /simple/api/conversations/{cid}/stream?from=0 HTTP/1.1\r\nHost: x\r\n\r\n".encode())   # ...and never reads
        while "req" not in captured: await asyncio.sleep(0.01)
        req = captured["req"]; t = req.transport; w = req._payload_writer
        async def feed(frame):          # make the run emit one text event whose SSE frame is `frame` bytes, wait until the handler wrote it
            before = w.output_size
            await q.put("x" * (frame - 37))     # 37 = len('data: {"type": "text", "delta": ""}\n\n')
            for _ in range(500):
                if w.output_size != before: break
                await asyncio.sleep(0.01)
            await asyncio.sleep(0.02)
        await asyncio.sleep(0.2)
        n = 0
        while True:                     # fill the kernel socket buffers of the stalled connection
            await feed(8000); n += 1
            if t.get_write_buffer_size() > 0:
                await asyncio.sleep(0.5)
                if t.get_write_buffer_size() > 0: break
            if n > 20000: print("INCONCLUSIVE: could not fill socket buffers"); sys.exit(2)
        hi = t.get_write_buffer_limits()[1]
        b, cnt = t.get_write_buffer_size(), w.buffer_size
        print(f"client stalled after {n} events (~{n * 8000 // 1024} KiB unread); transport buffer={b}, high-water={hi}, bytes since last drain={cnt}")
        if b + (LIMIT - 14 - cnt) + 40 <= hi or LIMIT - 14 - cnt < 64:      # first pass the drain point while the transport is not yet paused
            await feed(LIMIT + 1 - cnt)
            b, cnt = t.get_write_buffer_size(), w.buffer_size
            print(f"after one more event: transport buffer={b}, bytes since last drain={cnt}")
        await feed(LIMIT - 14 - cnt)    # (chunked framing adds 8 bytes) leaves the writer 6 bytes short of its drain point; last event of a quiet period (e.g. a long tool call / slow model round follows)
        print(f"last event written: transport buffer={t.get_write_buffer_size()}, bytes since last drain={w.buffer_size}, run blocked? lock held={rs.cond.locked()}")
        check("sanity: before the keepalive the run is not blocked", not rs.cond.locked())
        print("waiting 17 s for the server's keepalive to the stalled client ...")
        await asyncio.sleep(17)
        print(f"after keepalive: rs.cond locked={rs.cond.locked()}, transport buffer={t.get_write_buffer_size()}")
        await q.put("next token")       # the model keeps talking
        await asyncio.sleep(0.5)
        ntext = sum(1 for e in rs.events if e["type"] == "text")
        check("the run can still emit events (model output not frozen)", rs.events[-1].get("delta") == "next token")
        async def stop():
            return (await c.post(f"/simple/api/conversations/{cid}/cancel", json={})).status
        try:
            st = await asyncio.wait_for(stop(), 5)
        except asyncio.TimeoutError:
            st = "TIMEOUT after 5 s"
        print("POST /cancel (Stop button, from another healthy connection) ->", st)
        check("Stop works while one stream client is stalled", st == 200)
        check("run is no longer 'running' after Stop", not agent.is_running(cid))
        s.close()
    print("ALL OK" if not fails else f"FAILED: {fails}")
    sys.stdout.flush(); os._exit(1 if fails else 0)         # the frozen run would otherwise keep the loop from shutting down
asyncio.run(main())
