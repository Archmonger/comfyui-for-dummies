"""A discrete 24 GB card in a 32 GB RAM PC (or 48 GB card / 64 GB RAM, 16/16, 12/16 ...) satisfies total >= 0.75 * ram_total
and is described as unified memory shared with system RAM."""
import sys; sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
from _pre import check, done
from _hw import load, Dev, G
for label, vram, ram in (("RTX 4090 24 GB + 32 GB RAM", 25757220864, 33568063488),   # typical byte totals torch / psutil report
                         ("RTX A6000 48 GB + 64 GB RAM", 48 * G, 64 * G), ("RTX 4060 Ti 16 GB + 16 GB RAM", 16 * G, 16 * G)):
    hw = load([Dev("cuda", vram, vram - 2 * G, "cuda:0 NVIDIA GeForce RTX : cudaMallocAsync")], ram, ram // 2)
    b = hw.prompt_block()
    print("     " + label + ":\n       " + "\n       ".join(l for l in b.splitlines() if l.startswith("- ")))
    check(f"{label}: reported as VRAM, not as memory shared with system RAM", "- VRAM:" in b and "shared with system RAM" not in b)
done()
