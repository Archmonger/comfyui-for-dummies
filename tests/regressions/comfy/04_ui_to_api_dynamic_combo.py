"""ui_to_api ignores the nested widgets of a V3 DynamicCombo: it calls input_specs(info, t) without the node's values,
so the nested widget values that follow the combo in widgets_values are handed to the NEXT top-level widgets."""
import sys; sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
from _pre import check, done
from dummies import comfy_ops as ops
INFO = {
    "LoadImage": {"input": {"required": {"image": [["a.png"], {"image_upload": True}]}}, "output": ["IMAGE", "MASK"]},
    # shaped like core ResizeImageMaskNode: MatchType input, DynamicCombo resize_type, then a plain combo scale_method
    "ResizeImageMaskNode": {"input": {"required": {
        "input": ["COMFY_MATCHTYPE_V3", {"template": {"template_id": "t", "allowed_types": "IMAGE,MASK"}}],
        "resize_type": ["COMFY_DYNAMICCOMBO_V3", {"options": [
            {"key": "scale dimensions", "inputs": {"required": {"width": ["INT", {"default": 512, "min": 0, "max": 16384}],
                                                              "height": ["INT", {"default": 512, "min": 0, "max": 16384}],
                                                              "crop": [["disabled", "center"], {}]}}},
            {"key": "scale by multiplier", "inputs": {"required": {"multiplier": ["FLOAT", {"default": 1.0, "min": 0.01, "max": 8.0}]}}}]}],
        "scale_method": [["nearest-exact", "bilinear", "area"], {"default": "area"}]}}, "output": ["COMFY_MATCHTYPE_V3"]},
}
g = {"1": {"class_type": "LoadImage", "inputs": {"image": "a.png"}},
     "2": {"class_type": "ResizeImageMaskNode", "inputs": {"input": ["1", 0], "resize_type": "scale dimensions", "resize_type.width": 1024,
                                                           "resize_type.height": 768, "resize_type.crop": "center", "scale_method": "bilinear"}}}
check("graph is valid to begin with", ops.validate_graph(g, INFO) == [])
ui = ops.api_to_ui(g, INFO)
node = next(n for n in ui["nodes"] if n["type"] == "ResizeImageMaskNode")
print("     editor widgets_values:", node["widgets_values"])   # combo, its nested widgets, then scale_method (also the editor's order)
back = ops.ui_to_api(ui, INFO)
got = next(n for n in back.values() if n["class_type"] == "ResizeImageMaskNode")["inputs"]
print("     ui_to_api inputs:", got)
check("scale_method survives UI -> API", got.get("scale_method") == "bilinear", got.get("scale_method"))
check("nested resize_type.width survives UI -> API", got.get("resize_type.width") == 1024, got)
check("converted graph validates like the original", ops.validate_graph(back, INFO) == [], ops.validate_graph(back, INFO))
done()
