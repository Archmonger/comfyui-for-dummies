"""Links written with an integer node id ([4, 0] instead of ["4", 0]) pass validate_graph and are posted to ComfyUI unchanged.
ComfyUI's execution.validate_inputs does `o_id = val[0]; o_class_type = prompt[o_id]['class_type']` on a prompt whose keys are
JSON strings -> KeyError(4) -> HTTP 400 "exception_during_validation / Exception when validating node" for every output node."""
import sys, asyncio, time; sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
from _pre import check, done
from dummies import comfy_ops as ops, tools, store
INFO = {"EmptyLatentImage": {"input": {"required": {"width": ["INT", {}], "height": ["INT", {}], "batch_size": ["INT", {}]}}, "output": ["LATENT"]},
        "SaveLatent": {"input": {"required": {"samples": ["LATENT", {}], "filename_prefix": ["STRING", {"default": "x"}]}}, "output": [], "output_node": True}}
g = {"4": {"class_type": "EmptyLatentImage", "inputs": {"width": 512, "height": 512, "batch_size": 1}},
     "5": {"class_type": "SaveLatent", "inputs": {"samples": [4, 0], "filename_prefix": "x"}}}
problems = ops.validate_graph(g, INFO)
print("     validate_graph:", problems)
ops._info_cache.update(t=time.time() + 10 ** 6, data=INFO)
posted = []
async def fake_run(graph, **kw): posted.append(graph); return {"prompt_id": "x", "outputs": [], "seconds": 0.1}
ops.run_graph = fake_run
async def noop(_p): return None
r = asyncio.run(tools.REGISTRY["run_workflow"].handler(tools.ToolContext(store.create_conversation()["id"], {}, noop), {"graph": g}))
sent = posted[0]["5"]["inputs"]["samples"] if posted else None
print("     link sent to ComfyUI:", repr(sent))
def comfy_lookup(prompt, val):   # the lookup ComfyUI performs on the JSON-decoded prompt
    try: return prompt[val[0]]["class_type"]
    except KeyError as e: return f"KeyError({e})"
if posted: print("     ComfyUI's prompt[o_id] on that link:", comfy_lookup(posted[0], sent))
check("int link id is either reported or normalized to a string before queueing", bool(problems) or (sent is not None and isinstance(sent[0], str)), sent)
done()
