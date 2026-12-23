"""A V3 node whose OUTPUT is a MatchType is listed in /object_info with output type "COMFY_MATCHTYPE_V3".
ComfyUI's validate_node_input() returns True as soon as either side is MatchType; validate_graph rejects the link."""
import sys; sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
from _pre import check, done
from dummies import comfy_ops as ops
INFO = {
    "EmptyLatentImage": {"input": {"required": {"width": ["INT", {"default": 512}], "height": ["INT", {"default": 512}], "batch_size": ["INT", {"default": 1}]}}, "output": ["LATENT"]},
    "PrimitiveBoolean": {"input": {"required": {"value": ["BOOLEAN", {}]}}, "output": ["BOOLEAN"]},
    # comfy_extras/nodes_logic.py SwitchNode, as serialized by the V3 schema (get_v1_info: output=[o.io_type ...])
    "ComfySwitchNode": {"input": {"required": {
        "switch": ["BOOLEAN", {}],
        "on_false": ["COMFY_MATCHTYPE_V3", {"template": {"template_id": "switch", "allowed_types": "*"}, "lazy": True}],
        "on_true": ["COMFY_MATCHTYPE_V3", {"template": {"template_id": "switch", "allowed_types": "*"}, "lazy": True}]}},
        "output": ["COMFY_MATCHTYPE_V3"], "output_name": ["output"]},
    "VAEDecode": {"input": {"required": {"samples": ["LATENT", {}], "vae": ["VAE", {}]}}, "output": ["IMAGE"]},
    "VAELoader": {"input": {"required": {"vae_name": [["ae.safetensors"], {}]}}, "output": ["VAE"]},
}
g = {
    "1": {"class_type": "EmptyLatentImage", "inputs": {"width": 512, "height": 512, "batch_size": 1}},
    "2": {"class_type": "EmptyLatentImage", "inputs": {"width": 768, "height": 768, "batch_size": 1}},
    "3": {"class_type": "ComfySwitchNode", "inputs": {"switch": True, "on_false": ["1", 0], "on_true": ["2", 0]}},
    "4": {"class_type": "VAELoader", "inputs": {"vae_name": "ae.safetensors"}},
    "5": {"class_type": "VAEDecode", "inputs": {"samples": ["3", 0], "vae": ["4", 0]}},
}
p = ops.validate_graph(g, INFO)
check("MatchType output may feed a LATENT input (ComfyUI accepts it)", p == [], p)
done()
