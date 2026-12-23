"""run_graph checks the deadline BEFORE looking at /history. A job that finished during the last 1.5 s sleep is reported as
'Queued but never executed ... Nothing ran' (no progress messages seen, e.g. fully cached run or websocket unavailable) or as
'Timed out ... it was cancelled' -- and its outputs are thrown away."""
import sys, asyncio; sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
from _pre import check, done
from aiohttp import web
from dummies import comfy_ops as ops
import os
calls = []
async def main(send_ws):
    t0 = asyncio.get_event_loop().time()
    async def prompt(r): return web.json_response({"prompt_id": "p1", "number": 1, "node_errors": {}})
    async def history(r):
        calls.append("history")
        if asyncio.get_event_loop().time() - t0 < 0.5: return web.json_response({})
        return web.json_response({"p1": {"status": {"status_str": "success", "completed": True, "messages": []},
                                         "outputs": {"2": {"images": [{"filename": "out_00001_.png", "subfolder": "", "type": "output"}]}}}})
    async def queue_get(r): return web.json_response({"queue_running": [], "queue_pending": []})
    async def queue_post(r): calls.append("queue delete " + await r.text()); return web.json_response({})
    async def interrupt(r): calls.append("interrupt"); return web.json_response({})
    async def ws(r):
        w = web.WebSocketResponse(); await w.prepare(r)
        if send_ws: await w.send_json({"type": "executing", "data": {"node": "2", "prompt_id": "p1"}})
        await asyncio.sleep(5); return w
    app = web.Application()
    app.add_routes([web.post("/prompt", prompt), web.get("/history/{pid}", history), web.get("/queue", queue_get),
                    web.post("/queue", queue_post), web.post("/interrupt", interrupt), web.get("/ws", ws)])
    runner = web.AppRunner(app); await runner.setup(); site = web.TCPSite(runner, "127.0.0.1", 0); await site.start()
    os.environ["COMFYUI_DUMMIES_BASE"] = f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}"
    g = {"2": {"class_type": "SaveImage", "inputs": {}}}
    try:
        res = await ops.run_graph(g, timeout=1)
    except ops.WorkflowError as e:
        res = e
    await runner.cleanup()
    return res
for send_ws, label in ((False, "no progress messages seen"), (True, "progress messages seen")):
    calls.clear()
    res = asyncio.run(main(send_ws))
    print(f"     [{label}] job finished 0.5 s after queueing, timeout 1 s -> {res!r}")
    print("     requests:", calls)
    check(f"[{label}] finished job returns its outputs", isinstance(res, dict) and len(res.get("outputs", [])) == 1)
done()
