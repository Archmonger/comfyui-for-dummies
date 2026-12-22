"""Offline test of the hardware block in the system prompt."""
import sys, time, types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import importlib.util
spec = importlib.util.spec_from_file_location("hardware", Path(__file__).resolve().parent.parent / "dummies" / "hardware.py")
hw = importlib.util.module_from_spec(spec); spec.loader.exec_module(hw)

fails = []
def check(n, ok):
    print(("PASS " if ok else "FAIL ") + n); ok or fails.append(n)

check("nothing known -> empty", hw.prompt_block() == "")

G = 1024 ** 3
class Dev:
    def __init__(s, t, total=0, free=0, name=""): s.type, s.total, s.free, s.name = t, total, free, name
CPU = Dev("cpu", 64 * G, 40 * G)
state = {"devs": [Dev("cuda", 24 * G, 20 * G, "cuda:0 NVIDIA GeForce RTX 4090 : cudaMallocAsync")]}
mm = types.ModuleType("comfy.model_management")
mm.torch = types.SimpleNamespace(device=lambda n: CPU)
mm.get_torch_device = lambda: state["devs"][0]
mm.get_all_torch_devices = lambda: state["devs"]
mm.get_torch_device_name = lambda d: d.name
mm.get_total_memory = lambda d: d.total
mm.get_free_memory = lambda d: d.free
comfy = types.ModuleType("comfy"); comfy.model_management = mm
sys.modules["comfy"] = comfy; sys.modules["comfy.model_management"] = mm
b = hw.prompt_block()
check("discrete GPU: name cleaned", "- GPU: NVIDIA GeForce RTX 4090\n" in b)
check("discrete GPU: VRAM line", "- VRAM: 24 GB total, 4.0 GB in use, 20 GB free\n" in b and "nified" not in b)
check("RAM line", "- System RAM: 64 GB total, 24 GB in use, 40 GB free" in b)

state["devs"].append(Dev("cuda", 12 * G, 12 * G, "cuda:1 NVIDIA GeForce RTX 3060 : cudaMallocAsync"))
b = hw.prompt_block()
check("second GPU listed", "- GPU: NVIDIA GeForce RTX 3060\n- VRAM: 12 GB total, 0.0 GB in use, 12 GB free" in b)

state["devs"] = [Dev("mps", 64 * G, 40 * G, "mps")]
check("apple silicon is unified", "- Unified memory: 64 GB total, 24 GB in use, 40 GB free. It is shared" in hw.prompt_block())
state["devs"] = [Dev("cuda", 60 * G, 50 * G, "cuda:0 Some Integrated GPU : native")]
check("integrated GPU without a monitor is unified", "- Unified memory: 60 GB total" in hw.prompt_block())

mon = types.ModuleType("custom_nodes_x_monitor"); mon.__file__ = "/x/custom_nodes/Some-Monitor/__init__.py"
mon.gpu_stats = {"vram_total": 1024, "vram_used": 152, "vram_used_percent": 14, "gtt_total": 126976, "gtt_used": 37952, "gpu_name": "Radeon 8060S", "last_update": time.time()}
sys.modules["custom_nodes_x_monitor"] = mon
b = hw.prompt_block()
check("monitor: dedicated VRAM", "- Dedicated VRAM: 1.0 GB total, 0.1 GB in use, 0.9 GB free\n" in b)
check("monitor: GTT unified", "- GTT (Unified) memory: 124 GB total, 37 GB in use, 87 GB free. It is shared" in b)
check("monitor: its GPU name wins, core VRAM line replaced", "- GPU: Radeon 8060S\n" in b and "Unified memory: 60 GB" not in b)
mon.gpu_stats["last_update"] = time.time() - 900
check("stale monitor ignored", "GTT" not in hw.prompt_block())
mon.gpu_stats = {"gpus": [{"name": "RTX 4090", "vram_total": 24 * G, "vram_used": 6 * G, "gpu_utilization": 3}]}
b = hw.prompt_block()
check("monitor with a gpus list in bytes", "- GPU: RTX 4090\n- Dedicated VRAM: 24 GB total, 6.0 GB in use, 18 GB free" in b)
other = types.ModuleType("not_a_node"); other.__file__ = "/x/site-packages/lib.py"; other.gpu_stats = {"vram_total": 5, "vram_used": 1}
del sys.modules["custom_nodes_x_monitor"]; sys.modules["not_a_node"] = other
check("non custom-node modules ignored", "Dedicated" not in hw.prompt_block())
state["devs"] = [CPU]
check("cpu only", "No GPU" in hw.prompt_block())
print("ALL OK" if not fails else f"FAILED: {fails}")
sys.exit(1 if fails else 0)
