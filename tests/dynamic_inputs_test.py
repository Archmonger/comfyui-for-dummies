"""V3 dynamic inputs (DynamicCombo, Autogrow, DynamicGroup, MatchType) are flattened to dotted prompt keys."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from dummies import comfy_ops as ops  # noqa: E402

INFO = {
    "Loader": {"input": {"required": {}}, "output": ["MODEL", "IMAGE", "MASK", "LATENT"]},
    "Sparse": {"input": {"required": {
        "model": ["MODEL", {}],
        "selection": ["COMFY_DYNAMICCOMBO_V3", {"options": [
            {"key": "spark", "inputs": {"required": {"keep_percent": ["FLOAT", {"default": 20.0, "min": 0.5, "max": 95.0}]}}},
            {"key": "sol", "inputs": {"required": {"tau": ["FLOAT", {"default": 1.3, "min": 0.0, "max": 4.0}]},
                                      "optional": {"mode": ["COMFY_DYNAMICCOMBO_V3", {"options": [
                                          {"key": "fast", "inputs": {"required": {"level": ["INT", {"min": 0, "max": 3}]}}},
                                          {"key": "exact", "inputs": {}}]}]}}},
        ]}],
        "verbose": ["BOOLEAN", {"default": False}]}}, "output": ["MODEL"]},
    "Batch": {"input": {"required": {"images": ["COMFY_AUTOGROW_V3", {"template": {
        "input": {"required": {"image": ["IMAGE", {}]}}, "prefix": "image", "min": 2, "max": 50}}]}}, "output": ["IMAGE"]},
    "Loras": {"input": {"required": {"model": ["MODEL", {}], "loras": ["COMFY_DYNAMICGROUP_V3", {"min": 0, "max": 20, "template": {
        "required": {"lora_name": ["COMBO", {"options": ["a.safetensors", "b.safetensors"]}], "strength": ["FLOAT", {"min": -10, "max": 10}]}}}]}},
        "output": ["MODEL"]},
    "Blur": {"input": {"required": {"image": ["COMFY_MATCHTYPE_V3", {"template": {"template_id": "t", "allowed_types": "IMAGE,MASK"}}]}}, "output": ["IMAGE"]},
}
n = 0


def check(cond, what):
    global n
    n += 1
    assert cond, what


def v(node):
    return ops.validate_graph({"1": {"class_type": "Loader", "inputs": {}}, "2": node}, INFO)


S = lambda **i: {"class_type": "Sparse", "inputs": {"model": ["1", 0], "verbose": False, **i}}  # noqa: E731
check(v(S(**{"selection": "sol", "selection.tau": 1.3})) == [], "dotted nested input accepted")
check(v(S(**{"selection": "spark", "selection.keep_percent": 20})) == [], "other option accepted")
p = v(S(selection="sol"))
check(len(p) == 1 and "missing required input 'selection.tau'" in p[0], p)
p = v(S(selection="sol", tau=1.3))
check(any("unknown input 'tau'" in x and "Did you mean 'selection.tau'" in x for x in p), p)
p = v(S(**{"selection": "spark", "selection.tau": 1.3, "selection.keep_percent": 20}))
check(len(p) == 1 and "unknown input 'selection.tau'" in p[0], p)
p = v(S(selection={"selection": "sol", "tau": 1.3}))
check(any("plain string" in x and "selection.<input>" in x for x in p), p)
p = v(S(selection="nope"))
check(any("not an available option" in x and "spark" in x for x in p), p)
p = v(S(**{"selection": "sol", "selection.tau": 9}))
check(any("outside allowed range" in x for x in p), p)
check(v(S(**{"selection": "sol", "selection.tau": 1, "selection.mode": "fast", "selection.mode.level": 2})) == [], "nested combo")
p = v(S(**{"selection": "sol", "selection.tau": 1, "selection.mode": "fast"}))
check(len(p) == 1 and "selection.mode.level" in p[0], p)
check(v(S(**{"selection": "sol", "selection.tau": 1, "selection.mode": "exact"})) == [], "option without inputs")

B = lambda **i: {"class_type": "Batch", "inputs": i}  # noqa: E731
check(v(B(**{"images.image0": ["1", 1], "images.image1": ["1", 1], "images.image2": ["1", 1]})) == [], "autogrow accepted")
p = v(B(**{"images.image0": ["1", 1]}))
check(len(p) == 1 and "missing required input 'images.image1'" in p[0], p)
p = v(B(**{"images.image0": ["1", 1], "images.image1": ["1", 3]}))
check(any("expects IMAGE" in x for x in p), p)
p = v(B(**{"images.image0": ["1", 1], "images.image1": ["1", 1], "images.image50": ["1", 1]}))
check(any("unknown input 'images.image50'" in x for x in p), p)

L = lambda **i: {"class_type": "Loras", "inputs": {"model": ["1", 0], **i}}  # noqa: E731
check(v(L()) == [], "empty group")
check(v(L(**{"loras.0.lora_name": "a.safetensors", "loras.0.strength": 1.0})) == [], "group row")
p = v(L(**{"loras.0.lora_name": "zzz", "loras.0.strength": 1.0}))
check(any("not an available option" in x for x in p), p)
p = v(L(**{"loras.1.lora_name": "a.safetensors"}))
check(any("missing required input 'loras.1.strength'" in x for x in p), p)

check(v({"class_type": "Blur", "inputs": {"image": ["1", 2]}}) == [], "matchtype mask")
p = v({"class_type": "Blur", "inputs": {"image": ["1", 3]}})
check(any("expects IMAGE,MASK" in x for x in p), p)

doc = {s[0]: s for s in ops.input_specs(INFO, "Sparse", doc=True)}
check("selection.tau" in doc and "sol" in doc["selection.tau"][2]["when"], doc.keys())
check(doc["selection"][1] == ["spark", "sol"], doc["selection"])
check([s[0] for s in ops.input_specs(INFO, "Sparse")] == ["model", "selection", "verbose"], "no values: base inputs only")
ui = ops.api_to_ui({"1": {"class_type": "Loader", "inputs": {}}, "2": S(**{"selection": "sol", "selection.tau": 1.3})}, INFO) if hasattr(ops, "api_to_ui") else None
print(f"{n} checks\nALL OK")
