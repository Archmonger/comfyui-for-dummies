"""Shared offline harness for the frontend repros: REAL backend (dummies.routes) + REAL static frontend in headless
Chromium, with a throwaway data dir and a scripted fake model (same approach as tools/screenshots.py and tests/queue_test.py)."""
import asyncio, os, sys, tempfile, types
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
from dummies import agent, config, llm, routes, store, tools  # noqa: E402
from aiohttp import web  # noqa: E402

fails = []
def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (f"\n       {detail}" if detail else "")); ok or fails.append(name)
def finish():
    print("ALL OK" if not fails else f"FAILED ({len(fails)}): {fails}"); sys.stdout.flush(); os._exit(1 if fails else 0)

EP = {"id": "epA", "name": "Model A", "api_format": "openai_chat", "base_url": "http://llm.invalid/v1", "model": "model-a", "context_window": 128000}
EP_B = {"id": "epB", "name": "Model B", "api_format": "openai_chat", "base_url": "http://llm.invalid/v1", "model": "model-b", "context_window": 128000}
def seed_settings(**kw):
    config.save_settings({"endpoints": [EP, EP_B], "active_endpoint": "epA", "auto_title": False, "auto_suggestions": False, **kw})

def convo(title, msgs=(), endpoint="epA"):
    c = store.create_conversation(title, endpoint)
    for role, body in msgs:
        store.add_message(c["id"], role, body)
    return c["id"]

# ---- scripted fake model, as in tests/queue_test.py
ROUNDS = []          # each round: list of steps ("text", s) | ("reasoning", s) | ("call", id, args) | ("wait", asyncio.Event)
TOOL_GATE = {}       # n -> asyncio.Event the fake tool "t" waits on (missing = return at once)
def fake_agent():
    async def limits(ep): return ep
    async def prepare(history, ep, cid): return history
    async def compact(rs, ep, history, *a): return history
    agent.with_limits = limits; agent.prepare = prepare; agent.maybe_compact = compact
    agent.reviewer.schedule = lambda *a: None
    async def tool(ctx, args):
        g = TOOL_GATE.get(args.get("n"))
        if g: await g.wait()
        return tools.ToolResult("tool output")
    tools.REGISTRY["t"] = types.SimpleNamespace(handler=tool)
    tools.specs = lambda: [{"name": "t", "description": "test tool", "parameters": {}}]
    async def stream(ep, msgs, specs, max_tokens):
        for step in (ROUNDS.pop(0) if ROUNDS else [("text", "(script exhausted)")]):
            if step[0] == "wait": await step[1].wait()
            elif step[0] == "call": yield {"type": "tool_call", "id": step[1], "name": "t", "args": step[2]}
            else: yield {"type": step[0], "delta": step[1]}
    agent.stream_completion = stream

class Env:
    async def __aenter__(self):
        app = web.Application(); rt = web.RouteTableDef(); routes.register(rt); app.add_routes(rt)
        self.runner = web.AppRunner(app); await self.runner.setup()
        site = web.TCPSite(self.runner, "127.0.0.1", 0); await site.start()
        self.base = f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}/simple/"
        from playwright.async_api import async_playwright
        self.pw = await async_playwright().start()
        # The pip-resolved Playwright may want a newer browser build than the one installed: use what is on disk (no downloads).
        import glob
        exe = os.environ.get("CHROMIUM") or (sorted(glob.glob(os.path.expanduser("~/.cache/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell"))) or [None])[-1]
        self.browser = await self.pw.chromium.launch(**({"executable_path": exe} if exe else {}))
        self.errors = []
        return self
    async def page(self, **kw):
        pg = await self.browser.new_page(viewport={"width": 1280, "height": 820}, **kw)
        pg.on("pageerror", lambda e: self.errors.append(f"pageerror: {e}"))
        pg.on("console", lambda m: m.type == "error" and self.errors.append(f"console.error: {m.text}"))
        return pg
    async def __aexit__(self, *a):
        try: await self.browser.close(); await self.pw.stop()
        except Exception: pass
    def report_errors(self, allow=()):
        errs = [e for e in self.errors if not any(x in e for x in allow)]
        print("page errors / console errors:", errs if errs else "none")
        return errs

async def wait_idle(pg, timeout=8000):
    """Until the composer shows Send again (the run the page followed has ended)."""
    await pg.wait_for_function("document.querySelector('#send-btn').title === 'Send'", timeout=timeout)
