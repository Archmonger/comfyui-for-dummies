"""Load dummies/hardware.py standalone with a stubbed comfy.model_management (same approach as tests/hardware_test.py)."""
import importlib.util, sys, types
G = 1024 ** 3
class Dev:
    def __init__(s, t, total=0, free=0, name=""): s.type, s.total, s.free, s.name = t, total, free, name
def load(devs, ram_total, ram_free):
    cpu = Dev("cpu", ram_total, ram_free)
    mm = types.ModuleType("comfy.model_management")
    mm.torch = types.SimpleNamespace(device=lambda n: cpu)
    mm.get_torch_device = lambda: devs[0]; mm.get_all_torch_devices = lambda: devs
    mm.get_torch_device_name = lambda d: d.name; mm.get_total_memory = lambda d: d.total; mm.get_free_memory = lambda d: d.free
    comfy = types.ModuleType("comfy"); comfy.model_management = mm
    sys.modules["comfy"] = comfy; sys.modules["comfy.model_management"] = mm
    spec = importlib.util.spec_from_file_location("hardware", str(__import__("pathlib").Path(__file__).resolve().parents[3] / "dummies/hardware.py"))
    hw = importlib.util.module_from_spec(spec); spec.loader.exec_module(hw)
    return hw
