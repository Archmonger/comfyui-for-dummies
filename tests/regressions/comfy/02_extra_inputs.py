"""ComfyUI ignores prompt inputs a node class does not declare (validate_inputs only iterates the class's own inputs).
API-format exports from the editor routinely carry such keys, e.g. LoadImage {"image": ..., "upload": "image"}.
validate_graph reports them as problems, and run_workflow then refuses to run ("Workflow has problems; not run")."""
import sys, asyncio, json; sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
from _pre import check, done, TMP
from dummies import comfy_ops as ops, tools, store
INFO = {
    "LoadImage": {"input": {"required": {"image": [["example.png"], {"image_upload": True}]}}, "output": ["IMAGE", "MASK"]},
    "PreviewImage": {"input": {"required": {"images": ["IMAGE", {}]}}, "output": [], "output_node": True},
}
# exactly what "Save (API Format)" of older ComfyUI frontends writes for LoadImage
g = {"10": {"inputs": {"image": "example.png", "upload": "image"}, "class_type": "LoadImage", "_meta": {"title": "Load Image"}},
     "11": {"inputs": {"images": ["10", 0]}, "class_type": "PreviewImage"}}
p = ops.validate_graph(g, INFO)
check("editor API export with the 'upload' key validates", p == [], p)

# end to end: the user's API-format file in the editor workflows folder cannot be run
wf = TMP / "user" / "default" / "workflows"; wf.mkdir(parents=True); (wf / "my_api_export.json").write_text(json.dumps(g))
ops._info_cache.update(t=__import__("time").time() + 10 ** 6, data=INFO)   # object_info served from cache, no network
ran = []
async def fake_run(graph, **kw): ran.append(graph); return {"prompt_id": "x", "outputs": [], "seconds": 0.1}
ops.run_graph = fake_run
async def noop(_p): return None
c = store.create_conversation()
r = asyncio.run(tools.REGISTRY["run_workflow"].handler(tools.ToolContext(c["id"], {}, noop), {"workflow": "my_api_export"}))
check("run_workflow queues the exported workflow", bool(ran) and not r.is_error, r.text)
done()
