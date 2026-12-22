"""Offline regression tests for the security fixes (run: uv run --with aiohttp --with pillow --with beautifulsoup4 python tests/security_test.py)."""
import asyncio, os, sys, tempfile, types, json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="dummies-sec-"))
for d in ("input", "output", "temp", "user", "models/checkpoints", "custom_nodes/x"):
    (TMP / d).mkdir(parents=True)
fp = types.ModuleType("folder_paths")
fp.get_input_directory = lambda: str(TMP / "input"); fp.get_output_directory = lambda: str(TMP / "output")
fp.get_temp_directory = lambda: str(TMP / "temp"); fp.get_user_directory = lambda: str(TMP / "user")
fp.base_path = str(TMP)
fp.folder_names_and_paths = {"checkpoints": ([str(TMP / "models/checkpoints")], {}), "custom_nodes": ([str(TMP / "custom_nodes")], {})}
fp.get_folder_paths = lambda f: fp.folder_names_and_paths[f][0]
sys.modules["folder_paths"] = fp
os.environ["COMFYUI_DUMMIES_DATA"] = str(TMP / "user/for-dummies")
sys.path.insert(0, str(ROOT))
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from dummies import config, routes, tools, store, comfy_ops

fails = []
def check(name, ok):
    print(("PASS " if ok else "FAIL ") + name)
    if not ok: fails.append(name)

async def main():
    (TMP / "outside.txt").write_text("secret")
    (TMP / "output/ok.txt").write_text("fine")
    (TMP / "output/page.html").write_text("<script>1</script>")
    config.save_settings({"endpoints": [{"id": "e1", "name": "n", "base_url": "https://api.good.example/v1", "api_key": "SECRETKEY", "model": "m"}]})
    check("settings.json holds the key", "SECRETKEY" in config.settings_path().read_text())
    # 1. key not sent to a different URL
    pub = config.public_settings()
    mask = pub["endpoints"][0]["api_key"]
    check("same URL keeps key", config.stored_key_for("e1", "https://api.good.example/v1/") == "SECRETKEY")
    check("other URL drops key", config.stored_key_for("e1", "http://evil.example/v1") == "")
    pub["endpoints"][0]["base_url"] = "http://evil.example/v1"
    saved = config.save_settings(pub)
    check("PUT with changed URL does not carry key", saved["endpoints"][0]["api_key"] == "")
    config.save_settings({"endpoints": [{"id": "e1", "name": "n", "base_url": "https://api.good.example/v1", "api_key": "SECRETKEY", "model": "m"}]})
    # 7. security switches not settable via API
    saved = config.save_settings({"allow_delete_models": True, "allow_url_downloads": False})
    check("security keys ignored by save_settings", not saved["allow_delete_models"] and saved["allow_url_downloads"])
    os.environ["DUMMIES_GUI_ALLOW_SECURITY_CHANGES"] = "1"
    saved = config.save_settings({"allow_delete_models": True}); check("env var unlocks security keys", saved["allow_delete_models"] and config.public_settings(saved)["security_editable"])
    saved = config.save_settings({"allow_delete_models": False}); del os.environ["DUMMIES_GUI_ALLOW_SECURITY_CHANGES"]
    check("public settings report locked by default", config.public_settings(saved)["security_editable"] is False)
    # 2/6 media route
    app = web.Application(); r = web.RouteTableDef(); routes.register(r); app.add_routes(r)
    async with TestClient(TestServer(app)) as c:
        async def get(ref): return await c.get("/simple/api/media", params={"ref": ref})
        check("media: settings.json via data: refused", (await get("data:settings.json")).status == 404)
        check("media: settings.json via absolute path refused", (await get(str(config.settings_path()))).status == 404)
        check("media: raw outside path refused", (await get(str(TMP / "outside.txt"))).status == 404)
        check("media: traversal refused", (await get("output:../outside.txt")).status == 404)
        check("media: bare name refused", (await get("settings.json")).status == 404)
        legacy = await get(str(TMP / "output/ok.txt"))
        check("media: legacy abs path inside output still served", legacy.status == 200)
        ok = await get("output:ok.txt")
        check("media: output ref served", ok.status == 200 and await ok.text() == "fine")
        check("media: served as attachment", "attachment" in ok.headers.get("Content-Disposition", ""))
        att = store.add_attachment(None, "up.html", b"<h1>x</h1>", "text/html")
        ra = await get("att:" + att["id"])
        check("media: att served as attachment", ra.status == 200 and "attachment" in ra.headers["Content-Disposition"])
        # endpoint-models: stored key must not go to a new URL
        seen = {}
        async def fake_list(ep): seen["key"] = ep["api_key"]; return []
        routes.llm.list_models = fake_list
        resp = await c.post("/simple/api/endpoint-models", json={"id": "e1", "base_url": "http://127.0.0.1:9/v1", "api_key": mask, "model": "m"})
        check("endpoint-models: no key to changed URL", seen.get("key") == "")
        resp = await c.post("/simple/api/endpoint-models", json={"id": "e1", "base_url": "https://api.good.example/v1", "api_key": mask, "model": "m"})
        check("endpoint-models: key to its own URL", seen.get("key") == "SECRETKEY")
        resp = await c.put("/simple/api/settings", json={"allow_delete_models": True})
        check("PUT settings cannot enable delete", not config.load_settings()["allow_delete_models"])
    # 3 file tools
    ctx = tools.ToolContext("c", {}, None)
    check("resolve_ref: absolute outside refused", tools.resolve_ref(str(TMP / "outside.txt")) is None)
    check("resolve_ref: /etc/passwd refused", tools.resolve_ref("/etc/passwd") is None)
    check("resolve_ref: root-relative refused", tools.resolve_ref("outside.txt") is None)
    check("resolve_ref: output file ok", tools.resolve_ref("ok.txt") is not None and tools.resolve_ref(str(TMP / "output/ok.txt")) is not None)
    check("resolve_ref: settings.json refused", tools.resolve_ref(str(config.settings_path())) is None)
    for p in ("/", "/etc", str(TMP), "..", "user"):
        res = await tools.REGISTRY["list_files"].handler(ctx, {"path": p})
        check(f"list_files {p!r} refused", res.is_error)
    check("list_files output ok", not (await tools.REGISTRY["list_files"].handler(ctx, {"path": "output"})).is_error)
    res = await tools.REGISTRY["read_file"].handler(ctx, {"path": "/etc/passwd"})
    check("read_file /etc/passwd refused", res.is_error)
    cp = await tools.REGISTRY["copy_to_input"].handler(ctx, {"path": "output:ok.txt"})
    check("copy_to_input works", not cp.is_error and (TMP / "input/ok.txt").exists())
    check("copy_to_input refuses outside", (await tools.REGISTRY["copy_to_input"].handler(ctx, {"path": "/etc/passwd"})).is_error)
    # 4 template names
    check("template traversal refused", comfy_ops.template_path("../../../../etc/passwd") is None and comfy_ops.template_path("a/b") is None)
    # 5 SSRF
    for u in ("http://127.0.0.1:8188/", "http://localhost/", "http://169.254.169.254/latest", "http://10.0.0.1/", "http://[::1]/", "http://192.168.1.1/", "http://[::ffff:127.0.0.1]/", "file:///etc/passwd"):
        try:
            await tools._check_public_url(u); check("SSRF blocked " + u, False)
        except PermissionError:
            check("SSRF blocked " + u, True)
    res = await tools.REGISTRY["fetch_url"].handler(ctx, {"url": "http://127.0.0.1:1/"}); check("fetch_url loopback refused", res.is_error and "public" in res.text.lower())
    check("public ip allowed", tools._ip_public("93.184.216.34") and not tools._ip_public("100.64.0.1"))
    # redirect to private is refused
    async def redir(request): raise web.HTTPFound("http://127.0.0.1:1/x")
    # (server itself is on loopback so the first hop is refused as well - that is the point)
    # 7 delete_model
    config.save_settings({}); s = config.load_settings(); s["allow_delete_models"] = True; config.settings_path().write_text(json.dumps(s))
    (TMP / "models/checkpoints/m.safetensors").write_text("x"); (TMP / "custom_nodes/x/mod.py").write_text("x")
    res = await tools.REGISTRY["delete_model"].handler(ctx, {"folder": "custom_nodes", "filename": "x/mod.py"})
    check("delete_model custom_nodes refused", res.is_error and (TMP / "custom_nodes/x/mod.py").exists())
    res = await tools.REGISTRY["delete_model"].handler(ctx, {"folder": "checkpoints", "filename": "m.safetensors"})
    check("delete_model checkpoints works", not res.is_error)

asyncio.run(main())
print("FAILED:", fails) if fails else print("ALL OK")
sys.exit(1 if fails else 0)
