"""api_to_ui: a widget input that is linked (e.g. KSampler.seed fed by an INT node) gets no slot in widgets_values.
The editor fills widgets positionally from widgets_values, and a converted/linked widget still owns its slot(s)
(this repo's own ui_to_api says so: "converted widget still occupies a value slot"). So every later widget shifts."""
import sys; sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
from _pre import check, done
from dummies import comfy_ops as ops
INFO = {
    "PrimitiveInt": {"input": {"required": {"value": ["INT", {"control_after_generate": True}]}}, "output": ["INT"]},
    "Src": {"input": {"required": {}}, "output": ["MODEL", "CONDITIONING", "LATENT"]},
    "KSampler": {"input": {"required": {
        "model": ["MODEL", {}], "seed": ["INT", {"default": 0, "min": 0, "max": 2 ** 64 - 1, "control_after_generate": True}],
        "steps": ["INT", {"default": 20, "min": 1, "max": 10000}], "cfg": ["FLOAT", {"default": 8.0}],
        "sampler_name": [["euler", "dpmpp_2m"], {}], "scheduler": [["normal", "karras"], {}],
        "positive": ["CONDITIONING", {}], "negative": ["CONDITIONING", {}], "latent_image": ["LATENT", {}],
        "denoise": ["FLOAT", {"default": 1.0, "min": 0.0, "max": 1.0}]}}, "output": ["LATENT"]},
}
g = {"1": {"class_type": "Src", "inputs": {}},
     "2": {"class_type": "PrimitiveInt", "inputs": {"value": 42}},
     "3": {"class_type": "KSampler", "inputs": {"model": ["1", 0], "seed": ["2", 0], "steps": 30, "cfg": 4.5, "sampler_name": "dpmpp_2m",
                                                "scheduler": "karras", "positive": ["1", 1], "negative": ["1", 1], "latent_image": ["1", 2], "denoise": 0.6}}}
check("graph is valid to begin with", ops.validate_graph(g, INFO) == [])
ui = ops.api_to_ui(g, INFO)
ks = next(n for n in ui["nodes"] if n["type"] == "KSampler")
print("     KSampler widgets_values:", ks["widgets_values"])
# widgets of KSampler in the editor: seed, control_after_generate, steps, cfg, sampler_name, scheduler, denoise = 7 values
check("KSampler keeps 7 widget values when seed is linked", len(ks["widgets_values"]) == 7, ks["widgets_values"])
back = ops.ui_to_api(ui, INFO)
k2 = next(n for n in back.values() if n["class_type"] == "KSampler")["inputs"]
print("     round trip KSampler inputs:", {k: v for k, v in k2.items() if not isinstance(v, list)})
want = {k: v for k, v in g["3"]["inputs"].items() if not isinstance(v, list)}
check("api_to_ui -> ui_to_api keeps steps/cfg/sampler/scheduler/denoise", {k: v for k, v in k2.items() if not isinstance(v, list)} == want, k2)
done()
