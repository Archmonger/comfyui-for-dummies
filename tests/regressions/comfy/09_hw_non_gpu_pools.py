"""monitor_pools() takes every '<x>_total' / '<x>_used' pair of a monitor's stats dict as a GPU memory pool. A system monitor that
also (or only) tracks RAM / disk therefore gets those listed under the GPU, and the real VRAM line of the primary GPU is dropped."""
import sys, time, types; sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
from _pre import check, done
from _hw import load, Dev, G
hw = load([Dev("cuda", 12 * G, 10 * G, "cuda:0 NVIDIA GeForce RTX 3060 : cudaMallocAsync")], 64 * G, 40 * G)
mon = types.ModuleType("custom_nodes_sysmon"); mon.__file__ = "/x/custom_nodes/System-Monitor/__init__.py"
mon.stats = {"cpu_utilization": 7, "ram_total": 64 * G, "ram_used": 24 * G, "hdd_total": 931 * G, "hdd_used": 500 * G, "last_update": time.time()}
sys.modules["custom_nodes_sysmon"] = mon
b = hw.prompt_block()
print("     " + "\n     ".join(l for l in b.splitlines() if l.startswith("- ")))
check("the GPU's 12 GB VRAM is still reported", "12 GB total" in b)
check("disk space is not presented as a memory pool", "931 GB" not in b)
done()
