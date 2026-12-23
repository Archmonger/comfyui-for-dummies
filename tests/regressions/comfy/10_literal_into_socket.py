"""A plain string / number given to a link-only input (LATENT, MODEL, VAE ...) is accepted: "samples": "3" instead of ["3", 0]
(a typical model slip). ComfyUI's validate_inputs does not catch it either, so the run crashes inside the node."""
import sys; sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
from _pre import check, done
from dummies import comfy_ops as ops
INFO = {"EmptyLatentImage": {"input": {"required": {"width": ["INT", {}], "height": ["INT", {}], "batch_size": ["INT", {}]}}, "output": ["LATENT"]},
        "VAELoader": {"input": {"required": {"vae_name": [["ae.safetensors"], {}]}}, "output": ["VAE"]},
        "VAEDecode": {"input": {"required": {"samples": ["LATENT", {}], "vae": ["VAE", {}]}}, "output": ["IMAGE"]}}
g = {"3": {"class_type": "EmptyLatentImage", "inputs": {"width": 512, "height": 512, "batch_size": 1}},
     "4": {"class_type": "VAELoader", "inputs": {"vae_name": "ae.safetensors"}},
     "5": {"class_type": "VAEDecode", "inputs": {"samples": "3", "vae": ["4"]}}}
p = ops.validate_graph(g, INFO)
print("     validate_graph:", p)
check("string given to LATENT input is reported", any(".samples" in x or "'samples'" in x for x in p))
check("malformed link ['4'] given to VAE input is reported", any(".vae" in x or "'vae'" in x for x in p))
done()
