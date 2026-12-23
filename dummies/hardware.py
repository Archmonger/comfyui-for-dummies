"""GPU / memory facts for the system prompt, from what ComfyUI already measures.

The base is ComfyUI's own memory accounting (the source of /system_stats), which works for any vendor and for
CPU-only machines. When a hardware-monitor custom node is loaded and keeps live stats, its memory pools
(for example dedicated VRAM and "GTT (Unified)" memory) replace the single VRAM figure of the primary GPU."""
from __future__ import annotations

import re
import sys
import time
from typing import Any

MB = 1024 * 1024
_LABELS = {"vram": "Dedicated VRAM", "gtt": "GTT (Unified) memory", "shared": "Shared GPU memory", "unified": "Unified memory"}
_SHARED_NOTE = ". It is shared with system RAM and is where models are actually loaded, so treat it as the usable video memory"
_DISCRETE_RE = re.compile(
    r"\b(GeForce|GTX|Quadro|Tesla|TITAN|RTX|Radeon\s+(RX|VII|PRO\s+W)|Instinct|Arc\s+[AB]\d|Arc\s+Pro\s+[AB]|(A|H|B|L|V|P|T)\d{2,3})\b",
    re.I,
)


def _mb(v: Any) -> float:
    """Monitors report MB or bytes; anything too large to be MB is bytes."""
    v = float(v)
    return v / MB if v > 16 * MB else v


def monitor_pools() -> tuple[str, list[tuple[str, float, float]]]:
    """(gpu name, [(pool, total MB, used MB)]) from a loaded hardware-monitor custom node, found by shape rather than by name:
    a module-level stats dict (or its first entry under 'gpus') holding `<pool>_total` / `<pool>_used` pairs."""
    for mod in list(sys.modules.values()):
        if "custom_nodes" not in str(getattr(mod, "__file__", "") or ""):
            continue
        for attr in ("gpu_stats", "hardware_stats", "monitor_stats", "stats"):
            st = getattr(mod, attr, None)
            if not isinstance(st, dict):
                continue
            lu = st.get("last_update")
            if isinstance(lu, (int, float)) and lu and time.time() - lu > 120:
                continue   # the monitor stopped updating
            if isinstance(st.get("gpus"), list) and st["gpus"] and isinstance(st["gpus"][0], dict):
                st = st["gpus"][0]
            raw_pools = []
            for k, total in st.items():
                if not isinstance(k, str) or not k.endswith("_total") or isinstance(total, bool) or not isinstance(total, (int, float)) or total <= 0:
                    continue
                pool = k[:-6].lower()
                if pool not in _LABELS:
                    continue
                used = st.get(k[:-6] + "_used")
                if isinstance(used, (int, float)) and not isinstance(used, bool):
                    raw_pools.append((pool, float(total), float(used)))
            if raw_pools:
                scale = MB if any(t > 16 * MB for _, t, _ in raw_pools) else 1.0
                pools = [(p, t / scale, u / scale) for p, t, u in raw_pools]
                return str(st.get("gpu_name") or st.get("name") or ""), pools
    return "", []


def core_stats() -> dict[str, Any] | None:
    """What ComfyUI's /system_stats reports: every torch device (primary first) and system RAM, in bytes."""
    try:
        import comfy.model_management as mm  # type: ignore

        primary, cpu = mm.get_torch_device(), mm.torch.device("cpu")
        devs = [primary]
        try:
            devs += [d for d in mm.get_all_torch_devices() if d != primary]
        except Exception:
            pass
        return {"devices": [{"name": mm.get_torch_device_name(d), "type": d.type, "total": mm.get_total_memory(d), "free": mm.get_free_memory(d)} for d in devs],
                "ram_total": mm.get_total_memory(cpu), "ram_free": mm.get_free_memory(cpu)}
    except Exception:
        return None


def _gb(mb: float) -> str:
    g = mb / 1024
    return f"{g:.1f} GB" if g < 10 else f"{g:.0f} GB"


def _line(label: str, total_mb: float, used_mb: float) -> str:
    return f"- {label}: {_gb(total_mb)} total, {_gb(used_mb)} in use, {_gb(max(0, total_mb - used_mb))} free"


def _clean(name: str) -> str:
    return re.sub(r"^\w+(:\d+)?\s+|\s*:\s*\w+$", "", name).strip() or name


def prompt_block() -> str:
    core = core_stats()
    try:
        mon_name, pools = monitor_pools()
    except Exception:   # it reads other extensions' private data: never let that break a chat
        mon_name, pools = "", []
    if not core and not pools:
        return ""
    gpus = [d for d in (core or {}).get("devices", []) if d["type"] != "cpu"]
    lines: list[str] = []
    if pools:
        name = mon_name or (_clean(gpus[0]["name"]) if gpus else "")
        if name:
            lines.append(f"- GPU: {name}")
        for key, total, used in pools:
            shared = key in ("gtt", "shared", "unified")
            lines.append(_line(_LABELS.get(key, key.replace("_", " ")), total, used) + (_SHARED_NOTE if shared else ""))
        gpus = gpus[1:]
    for d in gpus:
        lines.append(f"- GPU: {_clean(d['name'])}")
        # Integrated graphics and Apple silicon have no memory of their own: their "VRAM" is system RAM.
        shared = (
            d["type"] == "mps"
            or (
                bool(core and core.get("ram_total"))
                and not _DISCRETE_RE.search(d.get("name") or "")
                and 0.75 * core["ram_total"] <= d["total"] <= 1.02 * core["ram_total"]
            )
        )
        lines.append(_line("Unified memory" if shared else "VRAM", d["total"] / MB, (d["total"] - d["free"]) / MB) + (_SHARED_NOTE if shared else ""))
    if core and not gpus and not pools:
        lines.append("- No GPU: models run on the CPU")
    if core:
        lines.append(_line("System RAM", core["ram_total"] / MB, (core["ram_total"] - core["ram_free"]) / MB))
    return ("\n\nHardware of this ComfyUI machine (measured when this chat started; totals are fixed, usage changes as models load and unload):\n"
            + "\n".join(lines)
            + "\nChoose models, resolutions and lengths that fit in this memory, and prefer smaller or quantized variants when a model would not fit.")
