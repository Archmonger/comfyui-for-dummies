"""ComfyUI integration: object_info, workflow storage/conversion/validation, execution."""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import time
import uuid
from pathlib import Path
from typing import Any, Awaitable, Callable

import aiohttp

from .config import data_dir

Graph = dict[str, dict[str, Any]]  # API format: {"3": {"class_type":..., "inputs": {...}}}

PRIMITIVE_TYPES = {"INT", "FLOAT", "STRING", "BOOLEAN", "COMBO"}
SEED_NAMES = {"seed", "noise_seed"}
SKIP_NODE_TYPES = {"Note", "MarkdownNote", "SetNode", "GetNode"}


class WorkflowError(Exception):
    pass


# ---------------------------------------------------------------- environment
def comfy_base() -> str:
    env = os.environ.get("COMFYUI_DUMMIES_BASE")
    if env:
        return env.rstrip("/")
    try:
        from server import PromptServer  # type: ignore

        inst = PromptServer.instance
        host = getattr(inst, "address", "127.0.0.1")
        if host in ("0.0.0.0", "::", "", None):
            host = "127.0.0.1"
        return f"http://{host}:{getattr(inst, 'port', 8188)}"
    except Exception:
        return "http://127.0.0.1:8188"


def comfy_dirs() -> dict[str, Path]:
    import folder_paths  # type: ignore

    return {
        "input": Path(folder_paths.get_input_directory()),
        "output": Path(folder_paths.get_output_directory()),
        "temp": Path(folder_paths.get_temp_directory()),
        "user": Path(folder_paths.get_user_directory()),
        "root": Path(folder_paths.base_path),
    }


def user_workflows_dir() -> Path:
    p = comfy_dirs()["user"] / "default" / "workflows"
    p.mkdir(parents=True, exist_ok=True)
    return p


def our_workflows_dir() -> Path:
    p = data_dir() / "workflows"
    p.mkdir(parents=True, exist_ok=True)
    return p


_info_cache: dict[str, Any] = {"t": 0.0, "data": None}


async def object_info(force: bool = False) -> dict[str, Any]:
    if not force and _info_cache["data"] and time.time() - _info_cache["t"] < 120:
        return _info_cache["data"]
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=120)) as s:
        async with s.get(f"{comfy_base()}/object_info") as r:
            r.raise_for_status()
            data = await r.json()
    _info_cache.update(t=time.time(), data=data)
    return data


async def get_json(path: str, timeout: float = 60) -> Any:
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout)) as s:
        async with s.get(f"{comfy_base()}{path}") as r:
            r.raise_for_status()
            return await r.json()


# ---------------------------------------------------------------- input specs
def _expand_inputs(out: list, sections: dict[str, Any], prefix: str, given: dict[str, Any] | None, when: str = "") -> None:
    """Flatten ComfyUI's V3 dynamic inputs into the dotted prompt keys the server expects (mirrors comfy_api parse_class_inputs).

    `given` holds the inputs actually supplied for a node, which decide which nested inputs exist. With given=None every
    possibility is listed for documentation, each tagged with opts["when"] / opts["note"].
    """
    doc = given is None
    for section, req in (("required", True), ("optional", False)):
        for name, spec in ((sections or {}).get(section) or {}).items():
            typ = spec[0] if spec else "*"
            opts = spec[1] if len(spec) > 1 and isinstance(spec[1], dict) else {}
            key = f"{prefix}.{name}" if prefix else name
            tag = {"when": when} if when else {}
            if typ == "COMFY_DYNAMICCOMBO_V3":
                options = [o for o in opts.get("options") or [] if isinstance(o, dict)]
                keys = [o.get("key") for o in options]
                base = {k: v for k, v in opts.items() if k != "options"}
                out.append((key, keys, {**base, **tag, "dynamic": "combo"}, req))
                for o in options:
                    if doc:
                        _expand_inputs(out, o.get("inputs") or {}, key, None, f"{key} = {o.get('key')!r}")
                    elif given.get(key) == o.get("key"):
                        _expand_inputs(out, o.get("inputs") or {}, key, given)
            elif typ == "COMFY_DYNAMICSLOT_V3":
                out.append((key, "*", {**opts, **tag, "forceInput": True}, False))
                if doc or key in given:
                    _expand_inputs(out, opts.get("inputs") or {}, key, given, when if not doc else f"{key} is linked")
            elif typ == "COMFY_AUTOGROW_V3":
                tpl = opts.get("template") or {}
                lo = int(tpl.get("min") or 0)
                names = list(tpl["names"]) if "names" in tpl else [f"{tpl.get('prefix', '')}{i}" for i in range(int(tpl.get("max") or 0))]
                inner, inner_req = None, True
                for sec, d in (tpl.get("input") or {}).items():
                    if d:
                        inner, inner_req = list(d.values())[0], sec == "required"
                        break
                if inner is None:
                    continue
                ityp = inner[0] if inner else "*"
                iopts = inner[1] if len(inner) > 1 and isinstance(inner[1], dict) else {}
                for i, n in enumerate(names):
                    k, r = f"{key}.{n}", i < lo and inner_req and req
                    if doc and i >= max(lo, 1):
                        break
                    if doc or r or k in given:
                        note = {"note": f"repeatable: {key}.{names[0]} … {key}.{names[-1]} ({lo}-{len(names)} of them)"} if doc and i == 0 else {}
                        out.append((k, ityp, {**iopts, **tag, **note}, r))
            elif typ == "COMFY_DYNAMICGROUP_V3":
                tpl = opts.get("template") or {}
                fields = [(f, s, sec == "required") for sec in ("required", "optional") for f, s in (tpl.get(sec) or {}).items()]
                rows = [0] if doc else sorted({int(m.group(1)) for g in given if (m := re.fullmatch(re.escape(key) + r"\.(\d+)\..+", g))})
                for row in rows:
                    for f, s, r in fields:
                        note = {"note": f"repeatable rows: {key}.<row>.{f} with row = 0, 1, … (max {opts.get('max', 20)} rows, min {opts.get('min', 0)})"} if doc else {}
                        out.append((f"{key}.{row}.{f}", s[0] if s else "*", {**(s[1] if len(s) > 1 and isinstance(s[1], dict) else {}), **tag, **note}, r and not doc))
            elif typ == "COMFY_MATCHTYPE_V3":
                out.append((key, (opts.get("template") or {}).get("allowed_types") or "*", {**opts, **tag}, req))
            else:
                out.append((key, typ, {**opts, **tag} if tag else opts, req and not when))


def input_specs(info: dict[str, Any], class_type: str, given: dict[str, Any] | None = None, doc: bool = False) -> list[tuple[str, Any, dict[str, Any], bool]]:
    """Ordered [(name, type_or_options, opts, required)] for a node class.

    Nested inputs of V3 dynamic inputs depend on the node's own values, so pass its `given` inputs; doc=True lists all of them.
    """
    node = info.get(class_type)
    if not node:
        return []
    out: list = []
    _expand_inputs(out, node.get("input") or {}, "", None if doc else (given or {}))
    return out


def is_widget(typ: Any, opts: dict[str, Any]) -> bool:
    if opts.get("forceInput"):
        return False
    return isinstance(typ, list) or typ in PRIMITIVE_TYPES


def type_name(typ: Any) -> str:
    return typ if isinstance(typ, str) else "COMBO"


def has_control_widget(name: str, typ: Any, opts: dict[str, Any]) -> bool:
    return bool(opts.get("control_after_generate")) or (typ == "INT" and name.rsplit(".", 1)[-1] in SEED_NAMES)


def has_upload_widget(opts: dict[str, Any]) -> bool:
    return any(opts.get(k) for k in ("image_upload", "video_upload", "audio_upload"))


# ---------------------------------------------------------------- UI -> API
def _links_by_id(ui: dict[str, Any]) -> dict[int, tuple[int, int]]:
    out = {}
    for l in ui.get("links", []) or []:
        if isinstance(l, dict):
            out[l["id"]] = (l["origin_id"], l["origin_slot"])
        else:
            out[l[0]] = (l[1], l[2])
    return out


def ui_to_api(ui: dict[str, Any], info: dict[str, Any]) -> Graph:
    """Best-effort conversion of an editor-format workflow into an API graph."""
    nodes = {n["id"]: n for n in ui.get("nodes", [])}
    links = _links_by_id(ui)
    unsupported: list[str] = []

    def resolve(origin_id: int, slot: int, depth: int = 0):
        """Follow Reroute / bypass chains to the real producing (node, slot)."""
        n = nodes.get(origin_id)
        if n is None or depth > 50:
            return None
        t = n.get("type")
        if t == "Reroute" or n.get("mode") == 4:
            for inp in n.get("inputs", []):
                if inp.get("link") is not None and (t == "Reroute" or _types_match(n, slot, inp)):
                    o = links.get(inp["link"])
                    return resolve(o[0], o[1], depth + 1) if o else None
            return None
        if n.get("mode") == 2 or t in SKIP_NODE_TYPES:
            return None
        return (origin_id, slot)

    def _types_match(n, slot, inp):
        outs = n.get("outputs", [])
        return slot < len(outs) and outs[slot].get("type") == inp.get("type")

    graph: Graph = {}
    prim_values: dict[int, Any] = {}
    for nid, n in nodes.items():
        if n.get("type") == "PrimitiveNode" and n.get("widgets_values"):
            prim_values[nid] = n["widgets_values"][0]

    for nid, n in nodes.items():
        t = n.get("type")
        if t in SKIP_NODE_TYPES or t in ("Reroute", "PrimitiveNode") or n.get("mode") in (2, 4):
            continue
        if t not in info:
            unsupported.append(f"{t} (node {nid})")
            continue
        inputs: dict[str, Any] = {}
        linked = {i["name"]: i for i in n.get("inputs", []) if i.get("link") is not None}
        named = n["widgets_values"] if isinstance(n.get("widgets_values"), dict) else {}   # some nodes store values by input name
        wv = [] if named else list(n.get("widgets_values") or [])
        wi = 0

        def consume_leaf(key: str, typ: Any, opts: dict[str, Any]) -> None:
            nonlocal wi
            if key in linked:
                o = links.get(linked[key]["link"])
                if o:
                    if o[0] in prim_values:
                        inputs[key] = prim_values[o[0]]
                    else:
                        r = resolve(o[0], o[1])
                        if r:
                            inputs[key] = [str(r[0]), r[1]]
                if is_widget(typ, opts):  # converted widget still occupies a value slot
                    wi += 1
                    if has_control_widget(key, typ, opts):
                        wi += 1
                    if has_upload_widget(opts):
                        wi += 1
                return
            if is_widget(typ, opts):
                if key in named:
                    inputs[key] = named[key]
                elif wi < len(wv):
                    inputs[key] = wv[wi]
                wi += 1
                if has_control_widget(key, typ, opts):
                    wi += 1
                if has_upload_widget(opts):
                    wi += 1

        def consume_sections(sections: dict[str, Any], prefix: str) -> None:
            for section in ("required", "optional"):
                for name, spec in ((sections or {}).get(section) or {}).items():
                    typ = spec[0] if spec else "*"
                    opts = spec[1] if len(spec) > 1 and isinstance(spec[1], dict) else {}
                    key = f"{prefix}.{name}" if prefix else name
                    if typ == "COMFY_DYNAMICCOMBO_V3":
                        options = [o for o in opts.get("options") or [] if isinstance(o, dict)]
                        keys = [o.get("key") for o in options]
                        consume_leaf(key, keys, opts)
                        chosen = inputs.get(key)
                        for o in options:
                            if o.get("key") == chosen:
                                consume_sections(o.get("inputs") or {}, key)
                                break
                    elif typ == "COMFY_DYNAMICSLOT_V3":
                        consume_leaf(key, "*", {**opts, "forceInput": True})
                        if key in inputs:
                            consume_sections(opts.get("inputs") or {}, key)
                    elif typ == "COMFY_AUTOGROW_V3":
                        tpl = opts.get("template") or {}
                        names = list(tpl["names"]) if "names" in tpl else [f"{tpl.get('prefix', '')}{i}" for i in range(int(tpl.get("max") or 0))]
                        inner = next((list(d.values())[0] for d in (tpl.get("input") or {}).values() if d), None)
                        if inner is not None:
                            ityp = inner[0] if inner else "*"
                            iopts = inner[1] if len(inner) > 1 and isinstance(inner[1], dict) else {}
                            for n_ in names:
                                k = f"{key}.{n_}"
                                if k in linked or k in named:
                                    consume_leaf(k, ityp, iopts)
                    elif typ == "COMFY_MATCHTYPE_V3":
                        consume_leaf(key, (opts.get("template") or {}).get("allowed_types") or "*", opts)
                    else:
                        consume_leaf(key, typ, opts)

        consume_sections(info[t].get("input") or {}, "")
        graph[str(nid)] = {"class_type": t, "inputs": inputs, "_meta": {"title": n.get("title") or t}}
    if unsupported:
        raise WorkflowError(
            "This workflow uses nodes that are not installed or not convertible (subgraphs/custom nodes): "
            + ", ".join(unsupported[:12])
        )
    return graph


# ---------------------------------------------------------------- API -> UI
def api_to_ui(graph: Graph, info: dict[str, Any]) -> dict[str, Any]:
    ids = list(graph)
    depth: dict[str, int] = {}

    def d(nid: str, stack=()) -> int:
        if nid in depth:
            return depth[nid]
        if nid in stack:
            return 0
        best = 0
        for v in graph[nid].get("inputs", {}).values():
            if _is_link(v) and str(v[0]) in graph:
                best = max(best, d(str(v[0]), stack + (nid,)) + 1)
        depth[nid] = best
        return best

    for i in ids:
        d(i)
    cols: dict[int, list[str]] = {}
    for i in ids:
        cols.setdefault(depth[i], []).append(i)

    int_ids = {nid: idx + 1 for idx, nid in enumerate(ids)}
    links: list[list[Any]] = []
    out_links: dict[tuple[str, int], list[int]] = {}
    ui_nodes = []
    link_id = 0
    pos: dict[str, tuple[int, int, int]] = {}
    for c in sorted(cols):
        y = 40
        for nid in cols[c]:
            specs = input_specs(info, graph[nid]["class_type"], graph[nid].get("inputs"))
            n_widgets = sum(1 for _, t, o, _ in specs if is_widget(t, o))
            height = 90 + 26 * max(n_widgets, 1) + 20 * len([1 for _, t, o, _ in specs if not is_widget(t, o)])
            pos[nid] = (60 + c * 400, y, height)
            y += height + 40

    for nid in ids:
        node = graph[nid]
        ct = node["class_type"]
        specs = input_specs(info, ct, node.get("inputs"))
        ninfo = info.get(ct, {})
        ui_inputs = []
        widgets_values: list[Any] = []
        for name, typ, opts, _req in specs:
            v = node.get("inputs", {}).get(name)
            if _is_link(v) and str(v[0]) in graph:
                link_id += 1
                ui_inputs.append({"name": name, "type": type_name(typ), "link": link_id,
                                  **({"widget": {"name": name}} if is_widget(typ, opts) else {})})
                out_type = _out_type(info, graph[str(v[0])]["class_type"], v[1])
                links.append([link_id, int_ids[str(v[0])], v[1], int_ids[nid], len(ui_inputs) - 1, out_type])
                out_links.setdefault((str(v[0]), v[1]), []).append(link_id)
                if is_widget(typ, opts):  # converted widget still owns its slot(s) in widgets_values
                    widgets_values.append(opts.get("default", _combo_default(typ)))
                    if has_control_widget(name, typ, opts):
                        widgets_values.append("randomize")
                    if has_upload_widget(opts):
                        widgets_values.append("image")
            elif is_widget(typ, opts):
                widgets_values.append(v if v is not None else opts.get("default", _combo_default(typ)))
                if has_control_widget(name, typ, opts):
                    widgets_values.append("randomize")
                if has_upload_widget(opts):
                    widgets_values.append("image")
        x, y, h = pos[nid]
        ui_nodes.append({
            "id": int_ids[nid], "type": ct, "pos": [x, y], "size": [340, h], "flags": {}, "order": depth[nid],
            "mode": 0, "inputs": ui_inputs, "outputs": [], "title": node.get("_meta", {}).get("title") or ninfo.get("display_name") or ct,
            "properties": {"Node name for S&R": ct}, "widgets_values": widgets_values,
            "_api_id": nid,
        })
    by_api = {n["_api_id"]: n for n in ui_nodes}
    for nid in ids:
        ninfo = info.get(graph[nid]["class_type"], {})
        names = ninfo.get("output_name") or ninfo.get("output") or []
        types = ninfo.get("output") or []
        outs = []
        for slot, tname in enumerate(types):
            outs.append({
                "name": names[slot] if slot < len(names) else tname, "type": tname if isinstance(tname, str) else "COMBO",
                "links": out_links.get((nid, slot)) or None, "slot_index": slot,
            })
        by_api[nid]["outputs"] = outs
    for n in ui_nodes:
        n.pop("_api_id")
    return {
        "id": str(uuid.uuid4()), "revision": 0, "last_node_id": len(ids), "last_link_id": link_id,
        "nodes": ui_nodes, "links": links, "groups": [], "config": {}, "extra": {"frontendVersion": "for-dummies"},
        "version": 0.4,
    }


def _combo_default(typ: Any) -> Any:
    return typ[0] if isinstance(typ, list) and typ else ""


def _out_type(info, class_type, slot) -> str:
    outs = info.get(class_type, {}).get("output", [])
    if slot < len(outs):
        return outs[slot] if isinstance(outs[slot], str) else "COMBO"
    return "*"


def _is_link(v: Any) -> bool:
    return (isinstance(v, list) and len(v) == 2
            and isinstance(v[1], int) and not isinstance(v[1], bool)
            and isinstance(v[0], (str, int)) and not isinstance(v[0], bool))


# ---------------------------------------------------------------- validation
def _types_compatible(out_type: str, in_type: str) -> bool:
    """ComfyUI types may be comma-joined unions (e.g. 'MESH,FILE_3D_GLB,...'); compatible if they share a member."""
    if in_type == "COMBO" or out_type == "COMFY_MATCHTYPE_V3" or in_type == "COMFY_MATCHTYPE_V3":
        return True
    o = {x.strip() for x in out_type.split(",")}
    i = {x.strip() for x in in_type.split(",")}
    return "*" in o or "*" in i or bool(o & i)


def _accepts_literal(typ: Any, opts: dict[str, Any]) -> bool:
    if opts.get("forceInput"):
        return False
    if is_widget(typ, opts):
        return True
    if isinstance(typ, str):
        parts = {x.strip() for x in typ.split(",")}
        return "*" in parts or bool(parts & PRIMITIVE_TYPES)
    return False


def validate_graph(graph: Graph, info: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    if not isinstance(graph, dict) or not graph:
        return ["Graph must be a non-empty object mapping node ids to {class_type, inputs}."]
    for nid, node in graph.items():
        if not isinstance(node, dict) or "class_type" not in node:
            problems.append(f"Node {nid}: missing class_type.")
            continue
        ct = node["class_type"]
        if ct not in info:
            problems.append(f"Node {nid}: unknown node type '{ct}' (use search_nodes to find the right name).")
            continue
        given = node.get("inputs") or {}
        if not isinstance(given, dict):
            problems.append(f"Node {nid} ({ct}): 'inputs' must be an object mapping input names to values.")
            continue
        specs = input_specs(info, ct, given)
        known = {s[0] for s in specs}
        dyn = {s[0] for s in specs if s[2].get("dynamic")}
        extra_ok: set[str] = set()
        if any(has_upload_widget(o) for _, _, o, _ in specs):
            extra_ok.add("upload")
        if any(has_control_widget(n, t, o) for n, t, o, _ in specs):
            extra_ok.add("control_after_generate")
        for name in given:
            if name not in known and name not in extra_ok:
                later = sorted({s[0] for s in input_specs(info, ct, doc=True) if s[0].endswith("." + name)})
                hint = f" Did you mean '{later[0]}'? Nested inputs use dotted keys and exist only for the matching option." if later else ""
                problems.append(f"Node {nid} ({ct}): unknown input '{name}'.{hint} Valid inputs: {', '.join(sorted(known))}")
        for name, typ, opts, req in specs:
            v = given.get(name)
            if v is None:
                if req:
                    problems.append(f"Node {nid} ({ct}): missing required input '{name}' ({type_name(typ)}).")
                continue
            if _is_link(v):
                if isinstance(v[0], int):
                    problems.append(f"Node {nid} ({ct}).{name}: link node id {v[0]} must be a string (\"{v[0]}\"), not an integer.")
                src = graph.get(str(v[0]))
                if not isinstance(src, dict):
                    problems.append(f"Node {nid} ({ct}).{name}: links to missing node {v[0]}.")
                else:
                    outs = info.get(src.get("class_type"), {}).get("output", [])
                    if v[1] < 0 or v[1] >= len(outs):
                        problems.append(f"Node {nid} ({ct}).{name}: node {v[0]} has no output slot {v[1]}.")
                    else:
                        ot = outs[v[1]]
                        it = type_name(typ)
                        if isinstance(ot, str) and not _types_compatible(ot, it):
                            problems.append(f"Node {nid} ({ct}).{name}: expects {it} but node {v[0]} slot {v[1]} outputs {ot}.")
            elif not _accepts_literal(typ, opts):
                problems.append(f"Node {nid} ({ct}).{name}: expects a link [\"<node_id>\", <slot>] of type {type_name(typ)}, got {v!r}.")
            elif name in dyn and isinstance(v, dict):
                problems.append(f"Node {nid} ({ct}).{name}: give the option name as a plain string (one of {', '.join(map(str, typ))}) "
                                f"and its nested inputs as separate dotted keys such as '{name}.<input>', not as an object.")
            elif isinstance(typ, list) and v not in typ:
                shown = ", ".join(map(str, typ[:12])) + (" ..." if len(typ) > 12 else "")
                problems.append(f"Node {nid} ({ct}).{name}: '{v}' is not an available option. Options: {shown}")
            elif typ == "COMBO" and opts.get("options") and v not in opts["options"]:
                shown = ", ".join(map(str, opts["options"][:12]))
                problems.append(f"Node {nid} ({ct}).{name}: '{v}' is not an available option. Options: {shown}")
            elif typ in ("INT", "FLOAT") and isinstance(v, (int, float)):
                if "min" in opts and v < opts["min"] or "max" in opts and v > opts["max"]:
                    problems.append(f"Node {nid} ({ct}).{name}: {v} outside allowed range [{opts.get('min')}, {opts.get('max')}].")
    return problems


async def validate_fresh(graph: Graph) -> list[str]:
    """Validate; if option lists may be stale (new uploads/models), refetch node info once."""
    problems = validate_graph(graph, await object_info())
    if any("not an available option" in x for x in problems):
        problems = validate_graph(graph, await object_info(force=True))
    return problems


# ---------------------------------------------------------------- workflow storage
def safe_wf_name(name: str) -> str:
    name = name.strip().replace("\\", "/")
    name = re.sub(r"\.json$", "", name, flags=re.I)
    name = re.sub(r"\.api$", "", name, flags=re.I)
    parts = [re.sub(r"[^\w .()\-]+", "_", p).strip(" .") for p in name.split("/") if p not in ("", ".", "..")]
    parts = [p for p in parts if p]
    if not parts:
        raise WorkflowError("Invalid workflow name.")
    return "/".join(parts)


def _is_ui_format(j: Any) -> bool:
    return isinstance(j, dict) and isinstance(j.get("nodes"), list)


def list_workflow_files() -> list[dict[str, Any]]:
    out = []
    for p in sorted(our_workflows_dir().rglob("*.api.json")):
        rel = p.relative_to(our_workflows_dir()).as_posix()[: -len(".api.json")]
        out.append({"name": rel, "source": "for-dummies", "format": "api", "path": str(p),
                    "modified": p.stat().st_mtime})
    root = user_workflows_dir()
    for p in sorted(root.rglob("*.json")):
        rel = p.relative_to(root).as_posix()
        if rel.startswith("ForDummies/"):
            continue  # editor exports of our own workflows
        out.append({"name": rel[:-5], "source": "editor", "format": "?", "path": str(p), "modified": p.stat().st_mtime})
    return out


def template_index() -> list[dict[str, Any]]:
    try:
        import comfyui_workflow_templates_json as t  # type: ignore

        idx = Path(t.__file__).parent / "templates" / "index.json"
    except Exception:
        return []
    try:
        cats = json.loads(idx.read_text("utf-8"))
    except Exception:
        return []
    out = []
    for c in cats:
        for t_ in c.get("templates", []):
            out.append({
                "name": t_["name"], "title": t_.get("title", ""), "description": t_.get("description", ""),
                "tags": t_.get("tags", []), "category": c.get("title", ""), "models": t_.get("models", []),
                "mediaType": t_.get("mediaType"),
            })
    return out


def template_path(name: str) -> Path | None:
    try:
        import comfyui_workflow_templates_json as t  # type: ignore
    except Exception:
        return None
    if not re.fullmatch(r"[\w .()\-]+", name or ""):   # flat template names only: no separators, no '..'
        return None
    p = Path(t.__file__).parent / "templates" / f"{name}.json"
    return p if p.exists() else None


async def load_workflow(name: str) -> tuple[Graph, str]:
    """Return (api_graph, canonical_name). Accepts our names, editor paths, or 'template:<name>'."""
    info = await object_info()
    if name.startswith("template:"):
        p = template_path(name.split(":", 1)[1])
        if not p:
            raise WorkflowError(f"No built-in template named '{name}'.")
        return ui_to_api(json.loads(p.read_text("utf-8")), info), name
    clean = safe_wf_name(name)
    ours = our_workflows_dir() / f"{clean}.api.json"
    if ours.exists():
        return json.loads(ours.read_text("utf-8")), clean
    root = user_workflows_dir()
    cand = root / f"{clean}.json"
    if not cand.exists():
        # case-insensitive / basename fallback
        matches = [p for p in root.rglob("*.json") if p.stem.lower() == Path(clean).name.lower()]
        if len(matches) == 1:
            cand = matches[0]
        else:
            raise WorkflowError(f"No workflow named '{name}'. Use list_workflows to see what exists.")
    j = json.loads(cand.read_text("utf-8"))
    if _is_ui_format(j):
        return ui_to_api(j, info), clean
    return j, clean


async def save_workflow(name: str, graph: Graph, description: str = "") -> tuple[str, list[str]]:
    if not isinstance(graph, dict) or not graph:
        raise WorkflowError("Nothing to save: the graph must be a non-empty object mapping node ids to {class_type, inputs}.")
    info = await object_info()
    clean = safe_wf_name(name)
    problems = await validate_fresh(graph)
    path = our_workflows_dir() / f"{clean}.api.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():  # one-step undo history
        bak = path.with_name(path.name + ".bak")
        bak.write_bytes(path.read_bytes())
    path.write_text(json.dumps(graph, indent=2, ensure_ascii=False), "utf-8")
    (path.parent / f"{Path(clean).name}.meta.json").write_text(
        json.dumps({"description": description, "saved": time.time()}), "utf-8"
    )
    try:  # editor-openable copy
        ui = api_to_ui(graph, info) if not any(p.startswith(("Node ", "Graph ")) and "unknown node type" in p for p in problems) else None
        if ui:
            out = user_workflows_dir() / "ForDummies" / f"{clean}.json"
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(ui), "utf-8")
    except Exception as e:  # never fail the save over the export
        problems.append(f"(editor export skipped: {e})")
    return clean, problems


def describe_graph(graph: Graph, info: dict[str, Any], max_str: int = 240) -> str:
    """Compact human/LLM-readable parameter listing."""
    lines = []
    for nid in sorted(graph, key=lambda x: (not x.isdigit(), int(x) if x.isdigit() else 0, x)):
        n = graph[nid]
        title = (n.get("_meta") or {}).get("title")
        head = f"[{nid}] {n['class_type']}" + (f' "{title}"' if title and title != n["class_type"] else "")
        parts = []
        for k, v in (n.get("inputs") or {}).items():
            if _is_link(v):
                parts.append(f"{k} <- [{v[0]}].{v[1]}")
            else:
                sv = json.dumps(v, ensure_ascii=False)
                parts.append(f"{k}={sv[:max_str] + '…' if len(sv) > max_str else sv}")
        lines.append(head + ("\n    " + "\n    ".join(parts) if parts else ""))
    return "\n".join(lines)


# ---------------------------------------------------------------- applying input overrides
def apply_inputs(graph: Graph, overrides: dict[str, Any], info: dict[str, Any] | None = None) -> list[str]:
    """overrides like {"6.text": "a cat", "3.seed": -1}. Returns list of applied notes.
    With `info` (object_info), a random seed stays inside the range the node accepts."""
    notes = []
    for key, val in (overrides or {}).items():
        if "." not in key:
            raise WorkflowError(f"Override key '{key}' must look like '<node_id>.<input_name>'.")
        nid, inp = key.split(".", 1)
        if nid not in graph:
            raise WorkflowError(f"Override '{key}': workflow has no node {nid}.")
        if val == -1 and inp in SEED_NAMES | {"seed", "noise_seed"}:
            lo, hi = 0, 2 ** 48 - 1
            node = graph[nid]
            for name, typ, opts, _req in input_specs(info or {}, node.get("class_type", ""), node.get("inputs")):
                if name == inp and typ == "INT":
                    with contextlib.suppress(TypeError, ValueError):
                        lo, hi = max(lo, int(opts.get("min", lo))), min(hi, int(opts.get("max", hi)))
            val = lo + int.from_bytes(os.urandom(8), "big") % (hi - lo + 1) if hi >= lo else lo
            notes.append(f"{key} randomized to {val}")
        graph[nid].setdefault("inputs", {})[inp] = val
    return notes


# ---------------------------------------------------------------- execution
ProgressCb = Callable[[dict[str, Any]], Awaitable[None]]


def collect_outputs(history_entry: dict[str, Any], graph: Graph) -> list[dict[str, Any]]:
    files = []
    for nid, out in (history_entry.get("outputs") or {}).items():
        for key, items in out.items():
            if not isinstance(items, list):
                continue
            for it in items:
                if isinstance(it, dict) and "filename" in it:
                    name = it["filename"]
                    ext = Path(name).suffix.lower()
                    kind = ("video" if ext in (".mp4", ".webm", ".mov", ".mkv") else
                            "image" if ext in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp") else
                            "audio" if ext in (".mp3", ".wav", ".flac", ".ogg", ".opus", ".m4a") else "file")
                    files.append({
                        "kind": kind, "filename": name, "subfolder": it.get("subfolder", ""),
                        "type": it.get("type", "output"), "node": nid,
                        "node_type": (graph.get(nid) or {}).get("class_type"),
                    })
                elif key == "text" and isinstance(it, str):
                    files.append({"kind": "text", "text": it, "node": nid})
    # Show real outputs first and drop duplicate temp previews when saved outputs exist.
    saved = [f for f in files if f.get("type") == "output"]
    return saved + [f for f in files if f.get("type") != "output" and (not saved or f.get("kind") == "text")]


def output_path(f: dict[str, Any]) -> Path:
    base = comfy_dirs()[f.get("type", "output")]
    return base / f.get("subfolder", "") / f["filename"]


async def run_graph(
    graph: Graph, *, on_progress: ProgressCb | None = None, timeout: float = 3600,
    ui_workflow: dict[str, Any] | None = None,
) -> dict[str, Any]:
    client_id = uuid.uuid4().hex
    body: dict[str, Any] = {"prompt": graph, "client_id": client_id}
    if ui_workflow:
        body["extra_data"] = {"extra_pnginfo": {"workflow": ui_workflow}}
    base = comfy_base()
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=None, connect=15)) as s:
        async with s.post(f"{base}/prompt", json=body) as r:
            text = await r.text()
            if r.status != 200:
                try:
                    j = json.loads(text)
                except Exception:
                    raise WorkflowError(f"ComfyUI rejected the prompt (HTTP {r.status}): {text[:800]}") from None
                raise WorkflowError(_format_validation_error(j))
            pid = json.loads(text)["prompt_id"]

        # Overall progress across every sampling stage: planned total = sum of literal `steps` inputs in the graph.
        planned = sum(int(v["inputs"]["steps"]) for v in graph.values()
                      if isinstance((v.get("inputs") or {}).get("steps"), int) and not isinstance(v["inputs"]["steps"], bool))
        state = {"done": 0, "node": None, "value": 0, "max": 0, "titles": {k: (v.get("_meta") or {}).get("title") or v["class_type"] for k, v in graph.items()}}

        async def ws_task():
            try:
                async with s.ws_connect(f"{base}/ws?clientId={client_id}", heartbeat=30) as ws:
                    async for msg in ws:
                        if msg.type != aiohttp.WSMsgType.TEXT:
                            continue
                        j = json.loads(msg.data)
                        d = j.get("data", {})
                        if d.get("prompt_id") not in (None, pid):
                            continue
                        if j["type"] == "executing" and d.get("node"):
                            state["done"] += state["max"]   # the previous stage finished
                            state.update(node=d["node"], value=0, max=0)
                        elif j["type"] == "progress":
                            state.update(value=d.get("value", 0), max=d.get("max", 0))
                        else:
                            continue
                        if on_progress:
                            await on_progress({
                                "stage": "running", "node": state["node"], "title": state["titles"].get(str(state["node"])),
                                "value": state["value"], "max": state["max"],
                                **({"total_value": state["done"] + state["value"], "total_max": max(planned, state["done"] + state["max"])}
                                   if state["max"] and (planned > state["max"] or state["done"]) else {}),
                            })
            except asyncio.CancelledError:
                raise
            except Exception:
                pass

        wt = asyncio.create_task(ws_task())
        t0 = time.time()
        try:
            while True:
                async with s.get(f"{base}/history/{pid}") as r:
                    hist = await r.json()
                if pid in hist:
                    entry = hist[pid]
                    st = entry.get("status", {})
                    if st.get("status_str") == "error":
                        if any(m[0] == "execution_interrupted" for m in st.get("messages", [])):
                            raise WorkflowError("The run was interrupted (stopped from the ComfyUI editor or queue) before it finished.")
                        msgs = [m for m in st.get("messages", []) if m[0] == "execution_error"]
                        detail = msgs[-1][1] if msgs else {}
                        raise WorkflowError(
                            f"Execution failed in node {detail.get('node_id')} ({detail.get('node_type')}): "
                            f"{detail.get('exception_message', 'unknown error')}".strip()
                        )
                    return {"prompt_id": pid, "outputs": collect_outputs(entry, graph), "seconds": round(time.time() - t0, 1)}
                elapsed = time.time() - t0
                if elapsed > timeout:
                    async with s.get(f"{base}/queue") as qr:
                        q = await qr.json()
                    if state["node"] is None and not any(i[1] == pid for i in q.get("queue_running", [])):
                        # Never started: remove only our queued prompt; never interrupt the job that is actually running.
                        async with s.post(f"{base}/queue", json={"delete": [pid]}):
                            pass
                        ahead = len(q.get("queue_running", [])) + sum(1 for i in q.get("queue_pending", []) if i[0] < next((j[0] for j in q.get("queue_pending", []) if j[1] == pid), 1 << 60))
                        raise WorkflowError(
                            f"Queued but never executed: waited {int(timeout)}s and the workflow did not start, so it was removed from the queue. "
                            f"ComfyUI runs one workflow at a time and {ahead} other job(s) were ahead of it (another workflow was still running). "
                            "Nothing ran and no settings were wrong. Wait for the running job to finish, or tell the user it is busy, then run it again "
                            "(optionally with a larger timeout_s).")
                    await _interrupt(s, base, pid)
                    raise WorkflowError(f"Timed out after {int(timeout)}s waiting for the workflow; it was cancelled.")
                if on_progress and state["node"] is None:
                    async with s.get(f"{base}/queue") as qr:
                        q = await qr.json()
                    pend = [i for i in q.get("queue_pending", []) if i[1] == pid]
                    await on_progress({"stage": "queued" if pend else "starting", "elapsed": round(elapsed)})
                await asyncio.sleep(min(1.5, max(0.05, timeout - elapsed + 0.05)))
        except asyncio.CancelledError:
            await asyncio.shield(_interrupt(s, base, pid))
            raise
        finally:
            wt.cancel()


async def _interrupt(s: aiohttp.ClientSession, base: str, pid: str) -> None:
    try:
        await s.post(f"{base}/queue", json={"delete": [pid]})
        await s.post(f"{base}/interrupt", json={"prompt_id": pid})
    except Exception:
        pass


def _format_validation_error(j: dict[str, Any]) -> str:
    err = j.get("error", {})
    lines = [f"ComfyUI rejected the workflow: {err.get('message', 'validation failed')}"]
    if err.get("details"):
        lines.append(str(err["details"]))
    for nid, ne in (j.get("node_errors") or {}).items():
        for e in ne.get("errors", []):
            lines.append(f"- node {nid} ({ne.get('class_type')}): {e.get('message')} {e.get('details', '')}".strip())
    return "\n".join(lines)
