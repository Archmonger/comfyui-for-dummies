"""_mb() guesses bytes-vs-MB per value. A monitor that reports bytes has totals far above the 16 MiB threshold but a small
'used' figure (an idle pool) below it, so 'used' is read as MB: 8 MiB in use becomes 8192 GB in use, 0 free."""
import sys, time, types; sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
from _pre import check, done
from _hw import load, Dev, G
MiB = 1024 * 1024
hw = load([Dev("cuda", 24 * G, 23 * G, "cuda:0 Some GPU : native")], 64 * G, 40 * G)
mon = types.ModuleType("custom_nodes_mon"); mon.__file__ = "/x/custom_nodes/Some-Monitor/__init__.py"
mon.gpu_stats = {"gpus": [{"name": "Radeon 8060S", "vram_total": 512 * MiB, "vram_used": 8 * MiB,          # bytes throughout
                           "gtt_total": 124 * G, "gtt_used": 12 * MiB}], "last_update": time.time()}
sys.modules["custom_nodes_mon"] = mon
name, pools = hw.monitor_pools()
print("     pools (name, total MB, used MB):", pools)
b = hw.prompt_block()
print("     " + "\n     ".join(l for l in b.splitlines() if l.startswith("- ")))
for key, total, used in pools:
    check(f"{key}: used ({used:.0f} MB) does not exceed total ({total:.0f} MB)", used <= total)
check("dedicated VRAM line: 0.5 GB total, 0.0 GB in use", "- Dedicated VRAM: 0.5 GB total, 0.0 GB in use, 0.5 GB free" in b)
done()
