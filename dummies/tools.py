"""Tools the LLM can call. Each handler returns a ToolResult."""
from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import json
import re
import shutil
import socket
import time
import urllib.parse
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

import aiohttp

from . import comfy_ops as ops
from . import media, store
from .config import data_dir

UA = "Mozilla/5.0 (X11; Linux x86_64) ComfyUI-For-Dummies/0.1"
MAX_TEXT = 12000


@dataclass
class ToolResult:
    text: str
    is_error: bool = False
    attach: list[dict[str, Any]] = field(default_factory=list)   # media the LLM should see
    display: list[dict[str, Any]] = field(default_factory=list)  # media shown to the user only
    present: list[dict[str, Any]] = field(default_factory=list)  # final results, always shown in the chat itself


@dataclass
class ToolContext:
    conv_id: str
    endpoint: dict[str, Any]
    progress: Callable[[dict[str, Any]], Awaitable[None]]


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]
    handler: Callable[[ToolContext, dict[str, Any]], Awaitable[ToolResult]]


REGISTRY: dict[str, Tool] = {}


def tool(name: str, description: str, props: dict[str, Any] | None = None, required: list[str] | None = None):
    def deco(fn):
        REGISTRY[name] = Tool(
            name, description,
            {"type": "object", "properties": props or {}, "required": required or []}, fn,
        )
        return fn
    return deco


def specs() -> list[dict[str, Any]]:
    from .config import load_settings
    s = load_settings()
    hidden = set()
    if not s.get("allow_hf_downloads", True):
        hidden |= {"huggingface_download"}
    if not s.get("allow_url_downloads", True):
        hidden |= {"download_url"}
    if not s.get("allow_delete_workflows", False):
        hidden.add("delete_workflow")
    if not s.get("allow_delete_models", False):
        hidden.add("delete_model")
    if not s.get("allow_web_search", True):
        hidden |= {"web_search", "web_image_search", "web_reverse_image_search"}
    if not s.get("memories_enabled", True):
        hidden |= {"add_memory", "edit_memory", "remove_memory", "list_memories", "search_memories", "get_memory"}
    return [{"name": t.name, "description": t.description, "parameters": t.parameters}
            for t in REGISTRY.values() if t.name not in hidden]


def _setting(key: str, default: Any = None) -> Any:
    from .config import load_settings
    return load_settings().get(key, default)


def err(msg: str) -> ToolResult:
    return ToolResult(msg, is_error=True)


def clip(s: str, n: int = MAX_TEXT) -> str:
    return s if len(s) <= n else s[:n] + f"\n… [truncated {len(s) - n} chars]"


# ---------------------------------------------------------------- path / ref helpers
MEDIA_REF = re.compile(r"^(att|output|input|temp|data):")


def ref_for_path(p: str | Path) -> str | None:
    """Turn a real file path into a servable ref (input:/output:/temp:/data:), or None if it is outside those folders."""
    rp = Path(p).resolve()
    d = ops.comfy_dirs()
    for kind in ("output", "input", "temp"):
        root = d[kind].resolve()
        if root in rp.parents:
            return f"{kind}:{rp.relative_to(root).as_posix()}"
    root = data_dir().resolve()
    for sub_ in ("attachments", "tmp", "frames"):
        if root / sub_ in rp.parents:
            return "data:" + rp.relative_to(root).as_posix()
    return None


def media_url(ref: str) -> str:
    if not MEDIA_REF.match(ref):
        ref = ref_for_path(ref) or ""
    return "/simple/api/media?ref=" + urllib.parse.quote(ref, safe="")


def output_ref(f: dict[str, Any]) -> str:
    sub = f.get("subfolder") or ""
    return f"{f.get('type', 'output')}:{sub + '/' if sub else ''}{f['filename']}"


def allowed_roots() -> list[Path]:
    """The only places the assistant (and the media route) may read: ComfyUI input/output/temp plus our own
    attachments/tmp/frames. Never the data folder itself (settings.json holds API keys) and never the ComfyUI root."""
    d = ops.comfy_dirs()
    return [d["input"].resolve(), d["output"].resolve(), d["temp"].resolve(),
            *((data_dir() / s).resolve() for s in ("attachments", "tmp", "frames"))]


def resolve_ref(ref: str, conv_id: str | None = None) -> Path | None:
    """Map an attachment id/name, 'output:sub/file', or a plain path to a real file."""
    p = _resolve_ref(ref.strip(), conv_id)
    return p if p and p.is_file() and is_servable(p) else None   # a folder ('output:') is not something to read or show


def _resolve_ref(ref: str, conv_id: str | None) -> Path | None:
    if ref.startswith("att:"):
        a = store.get_attachment(ref[4:])
        return Path(a["path"]) if a else None
    d = ops.comfy_dirs()
    m = re.match(r"^(output|input|temp):(.*)$", ref)
    if m:
        return (d[m.group(1)] / m.group(2)).resolve()
    if ref.startswith("data:"):
        return (data_dir() / ref[5:]).resolve()
    a = store.find_attachment_by_name(ref, conv_id) or store.find_attachment_by_name(ref)
    if a:
        return Path(a["path"])
    p = Path(ref).expanduser()
    if p.is_absolute():
        return p
    for base in (d["output"], d["input"], d["temp"]):
        c = base / ref
        if c.exists():
            return c
    return None


def is_servable(p: Path) -> bool:
    rp = p.resolve()
    return any(r == rp or r in rp.parents for r in allowed_roots())


def _ip_public(ip: str) -> bool:
    a = ipaddress.ip_address(ip.split("%")[0])
    if a.version == 6:
        # IPv6 forms that carry an IPv4 address reach that IPv4 host: judge them by it
        inner = a.ipv4_mapped or a.sixtofour or (a.teredo[1] if a.teredo else None)
        if inner is None and any(a in n for n in _V4_IN_V6):
            inner = ipaddress.ip_address(int(a) & 0xFFFFFFFF)
        if inner is not None:
            a = inner
    return a.is_global and not a.is_multicast


# NAT64 (well-known and local-use prefixes) and IPv4-translated (SIIT) addresses: the last 32 bits are an IPv4 address
_V4_IN_V6 = [ipaddress.ip_network(n) for n in ("64:ff9b::/96", "64:ff9b:1::/48", "::ffff:0:0:0/96")]


def _why(e: BaseException) -> str:
    """Text of an exception for the model; timeouts have none of their own."""
    if isinstance(e, asyncio.TimeoutError):
        return "timed out (the server took too long to answer)"
    return str(e) or type(e).__name__


def _as_list(v: Any) -> list[Any]:
    """A list argument that the model may have sent as a single value or as text ('48', '[12, 48]', '12, 48')."""
    if v is None or v == "":
        return []
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except ValueError:
            return [x.strip() for x in v.split(",") if x.strip()]
    return list(v) if isinstance(v, (list, tuple)) else [v]


async def _check_public_url(url: str) -> None:
    """Refuse URLs that point at loopback, private, link-local or otherwise non-public addresses."""
    u = urllib.parse.urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise PermissionError("Only http(s) URLs are allowed.")
    host = u.hostname
    try:
        ips = [str(ipaddress.ip_address(host))]
    except ValueError:
        infos = await asyncio.get_running_loop().getaddrinfo(host, u.port or 443, type=socket.SOCK_STREAM)
        ips = list({i[4][0] for i in infos})
    if not ips or not all(_ip_public(i) for i in ips):
        raise PermissionError(f"Refused: {host} is not a public internet address (loopback, private and link-local addresses are blocked).")


class _PublicOnlyResolver(aiohttp.abc.AbstractResolver):
    """Re-checks the addresses at connect time too, so DNS rebinding cannot slip a private IP in after the check."""

    async def resolve(self, host, port=0, family=socket.AF_INET):
        infos = await asyncio.get_running_loop().getaddrinfo(host, port, family=family, type=socket.SOCK_STREAM)
        if not infos or not all(_ip_public(i[4][0]) for i in infos):
            raise OSError(f"Refused: {host} is not a public internet address.")
        return [{"hostname": host, "host": i[4][0], "port": port, "family": i[0], "proto": 0, "flags": 0} for i in infos]

    async def close(self):
        return None


def public_session(**kw) -> aiohttp.ClientSession:
    return aiohttp.ClientSession(connector=aiohttp.TCPConnector(resolver=_PublicOnlyResolver()), **kw)


@contextlib.asynccontextmanager
async def public_get(s: aiohttp.ClientSession, url: str, max_redirects: int = 5):
    """GET that checks every hop (redirects included) against the public-address rule."""
    for _ in range(max_redirects + 1):
        await _check_public_url(url)
        r = await s.get(url, allow_redirects=False)
        if r.status in (301, 302, 303, 307, 308) and r.headers.get("Location"):
            url = urllib.parse.urljoin(str(r.url), r.headers["Location"])
            r.release()
            continue
        try:
            yield r
        finally:
            r.release()
        return
    raise RuntimeError("Too many redirects.")


async def _download(url: str, max_bytes: int = 200 * 1024 * 1024) -> tuple[bytes, str]:
    async with public_session(headers={"User-Agent": UA}, timeout=aiohttp.ClientTimeout(total=300)) as s:
        async with public_get(s, url) as r:
            if r.status >= 400:
                raise RuntimeError(f"HTTP {r.status} fetching {url}")
            buf = bytearray()
            async for chunk in r.content.iter_chunked(1 << 16):
                buf.extend(chunk)
                if len(buf) > max_bytes:
                    raise RuntimeError("download exceeds size limit")
            return bytes(buf), r.headers.get("Content-Type", "")


SCRATCH_DAYS = 30


def scratch_dir(name: str) -> Path:
    """data/<name> for throwaway files (URL downloads, video frames). Old files are pruned on first use after start;
    chats older than that lose those thumbnails, which the UI and the prompt builder both tolerate."""
    d = data_dir() / name
    if name not in _pruned:
        _pruned.add(name)
        d.mkdir(parents=True, exist_ok=True)
        cutoff = time.time() - SCRATCH_DAYS * 86400
        for f in d.iterdir():
            with contextlib.suppress(OSError):
                if f.is_file() and f.stat().st_mtime < cutoff:
                    f.unlink()
    return d


_pruned: set[str] = set()


async def resolve_media_arg(ctx: ToolContext, ref: str, suffix: str = "") -> Path:
    if re.match(r"^https?://", ref):
        if not _setting("allow_url_downloads", True):
            raise PermissionError("Downloading content from URLs is disabled in Settings > Security.")
        data, ctype = await _download(ref)
        ext = Path(urllib.parse.urlparse(ref).path).suffix or suffix or (".jpg" if "image" in ctype else ".mp4")
        p = scratch_dir("tmp") / f"{uuid.uuid4().hex[:10]}{ext}"
        await asyncio.to_thread(p.write_bytes, data)
        return p
    p = resolve_ref(ref, ctx.conv_id)
    if not p or not p.exists():
        raise FileNotFoundError(f"Could not find '{ref}'. Use a ref like 'output:sub/file.png', an attachment name, or a path.")
    return p


def html_to_text(html: str) -> str:
    try:
        from bs4 import BeautifulSoup  # type: ignore

        soup = BeautifulSoup(html, "html.parser")
        for t in soup(["script", "style", "noscript", "svg", "nav", "footer", "header"]):   # not <form>: ASP.NET pages wrap the whole body in one
            t.decompose()
        title = soup.title.get_text(strip=True) if soup.title else ""
        text = soup.get_text("\n", strip=True)
        return (f"# {title}\n\n" if title else "") + text
    except Exception:
        t = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", html)
        t = re.sub(r"(?s)<[^>]+>", " ", t)
        return re.sub(r"[ \t]+\n|\n{3,}|[ \t]{2,}", "\n", t)


# ================================================================ workflows
@tool("list_workflows",
      "List workflows the user can run: ones created by this assistant and ones saved in the ComfyUI editor.",
      {"search": {"type": "string", "description": "Optional text to filter names."}})
async def t_list_workflows(ctx, a):
    q = (a.get("search") or "").lower()
    items = [w for w in ops.list_workflow_files() if q in w["name"].lower()]
    if not items:
        return ToolResult("No saved workflows" + (f" matching '{q}'." if q else ". Create one with save_workflow, or search_templates for a starting point."))
    lines = [f"- {w['name']}  ({w['source']})" for w in items[:200]]
    return ToolResult("\n".join(lines))


@tool("delete_workflow", "Permanently delete a workflow by name (from list_workflows). Cannot be undone.",
      {"name": {"type": "string"}}, ["name"])
async def t_delete_workflow(ctx, a):
    if not _setting("allow_delete_workflows", False):
        return err("Deleting workflows is disabled in Settings > Security.")
    name = a["name"]
    if name.startswith("template:"):
        return err("Built-in templates cannot be deleted.")
    clean = ops.safe_wf_name(name)
    root = ops.user_workflows_dir().resolve()
    ours = ops.our_workflows_dir()
    cands = [ours / f"{clean}.api.json", ours / f"{clean}.api.json.bak", ours / f"{clean}.meta.json", root / "ForDummies" / f"{clean}.json"]
    if not cands[0].exists():   # the name is ours first (as in load_workflow): a same-named workflow the user made in the editor stays
        cands.append(root / f"{clean}.json")
    gone = []
    for p in cands:
        rp = p.resolve()
        if p.exists() and (ops.our_workflows_dir().resolve() in rp.parents or root in rp.parents):
            p.unlink()
            gone.append(p.name)
    if not gone:
        return err(f"No workflow named '{name}'.")
    return ToolResult(f"Deleted {', '.join(gone)}.")


@tool("read_workflow",
      "Read a workflow (by name from list_workflows, or 'template:<name>' from search_templates) and return its nodes "
      "and parameters so you can decide what to change. format=json returns the raw API graph for editing.",
      {"name": {"type": "string"}, "format": {"type": "string", "enum": ["summary", "json"]}}, ["name"])
async def t_read_workflow(ctx, a):
    try:
        graph, name = await ops.load_workflow(a["name"])
    except Exception as e:
        return err(str(e))
    info = await ops.object_info()
    if a.get("format") == "json":
        return ToolResult(clip(json.dumps(graph, ensure_ascii=False), 40000))
    return ToolResult(f"Workflow '{name}' ({len(graph)} nodes). Format: [node_id] ClassType, inputs; 'x <- [n].s' = linked to output slot s of node n.\n\n"
                      + clip(ops.describe_graph(graph, info), 30000))


@tool("save_workflow",
      "Create or replace a workflow. `graph` is ComfyUI API format: {\"<node_id>\": {\"class_type\": str, \"inputs\": {name: value | [\"<src_node_id>\", output_slot]}}}. "
      "It is validated against the installed nodes/models; fix any reported problems. It also becomes openable in the ComfyUI editor.",
      {"name": {"type": "string", "description": "Short descriptive name, e.g. 'qwen-image-text-to-image'."},
       "graph": {"type": "object"}, "description": {"type": "string"}}, ["name", "graph"])
async def t_save_workflow(ctx, a):
    graph = a["graph"]
    if isinstance(graph, str):
        try:
            graph = json.loads(graph)
        except Exception:
            return err("graph must be a JSON object.")
    try:
        name, problems = await ops.save_workflow(a["name"], graph, a.get("description", ""))
    except Exception as e:
        return err(str(e))
    msg = f"Saved workflow '{name}' ({len(graph)} nodes)."
    if problems:
        msg += "\nValidation problems to fix before running:\n- " + "\n- ".join(problems[:40])
    else:
        msg += " Validation passed."
    return ToolResult(msg, is_error=False)


@tool("edit_workflow",
      "Apply small edits to a saved workflow. operations is a list of objects: "
      "{op:'set_input', node, input, value} | {op:'add_node', node (new id), class_type, inputs} | "
      "{op:'remove_node', node} | {op:'connect', node, input, from_node, from_slot}.",
      {"name": {"type": "string"},
       "operations": {"type": "array", "items": {"type": "object"}}}, ["name", "operations"])
async def t_edit_workflow(ctx, a):
    try:
        graph, name = await ops.load_workflow(a["name"])
    except Exception as e:
        return err(str(e))
    log = []
    for op in a["operations"]:
        k = op.get("op")
        n = str(op.get("node", ""))
        if k == "set_input":
            if n not in graph:
                return err(f"No node {n}.")
            graph[n].setdefault("inputs", {})[op["input"]] = op["value"]
            log.append(f"set {n}.{op['input']}")
        elif k == "add_node":
            if not n.strip():
                return err("add_node needs `node`: the id for the new node (a number not used yet).")
            if not op.get("class_type"):
                return err("add_node needs `class_type`.")
            if n in graph:
                return err(f"Node id {n} already exists.")
            graph[n] = {"class_type": op["class_type"], "inputs": op.get("inputs") or {}}
            log.append(f"added {n} ({op['class_type']})")
        elif k == "remove_node":
            if n not in graph:
                return err(f"No node {n}.")
            graph.pop(n)
            for node in graph.values():
                for key, v in list(node.get("inputs", {}).items()):
                    if ops._is_link(v) and str(v[0]) == n:
                        del node["inputs"][key]
            log.append(f"removed {n}")
        elif k == "connect":
            if n not in graph:
                return err(f"No node {n}.")
            graph[n].setdefault("inputs", {})[op["input"]] = [str(op["from_node"]), int(op.get("from_slot", 0))]
            log.append(f"connected {op['from_node']}.{op.get('from_slot', 0)} -> {n}.{op['input']}")
        else:
            return err(f"Unknown op '{k}'.")
    # Editing a template/editor workflow forks it into our own store.
    save_as = a["name"] if not a["name"].startswith("template:") else a["name"].split(":", 1)[1]
    name, problems = await ops.save_workflow(save_as, graph)
    msg = f"Applied: {'; '.join(log)}. Saved as '{name}'."
    if problems:
        msg += "\nValidation problems:\n- " + "\n- ".join(problems[:40])
    return ToolResult(msg)


@tool("run_workflow",
      "Run a workflow on this ComfyUI server and wait for the result. YOU choose all parameters. Pass `inputs` as "
      "{\"<node_id>.<input_name>\": value} overrides (e.g. {\"6.text\": \"a red fox\", \"3.seed\": -1}; seed -1 = random). "
      "Use read_workflow first to see node ids. Returns output file refs you can pass to view_image / view_video. "
      "Videos can take many minutes; the user sees progress.",
      {"workflow": {"type": "string", "description": "Saved workflow name or template:<name>."},
       "inputs": {"type": "object"},
       "graph": {"type": "object", "description": "Optional inline API graph instead of a saved workflow."},
       "timeout_s": {"type": "number"}})
async def t_run_workflow(ctx, a):
    try:
        if a.get("graph"):
            graph = a["graph"]
            wf_name = "inline"
        elif a.get("workflow"):
            graph, wf_name = await ops.load_workflow(a["workflow"])
        else:
            return err("Provide `workflow` or `graph`.")
        import copy

        graph = copy.deepcopy(graph)
        info = await ops.object_info()
        notes = ops.apply_inputs(graph, a.get("inputs") or {}, info)
        problems = await ops.validate_fresh(graph)
        if problems:
            return err("Workflow has problems; not run:\n- " + "\n- ".join(problems[:40]))
        ui = None
        try:
            ui = ops.api_to_ui(graph, info)
        except Exception:
            pass
        await ctx.progress({"stage": "queued", "workflow": wf_name})
        res = await ops.run_graph(graph, on_progress=lambda p: ctx.progress({**p, "workflow": wf_name}),
                                  timeout=float(a.get("timeout_s") or 3600), ui_workflow=ui)
    except Exception as e:
        return err(str(e))
    lines = [f"Workflow '{wf_name}' finished in {res['seconds']}s."] + [f"Applied: {n}" for n in notes]
    display = []
    for f in res["outputs"]:
        if f["kind"] == "text":
            lines.append(f"- text output (node {f['node']}): {clip(f['text'], 2000)}")
            continue
        ref = output_ref(f)
        lines.append(f"- {f['kind']}: {ref}  (from node {f['node']} {f.get('node_type') or ''})")
        display.append({"kind": f["kind"], "url": media_url(ref), "name": f["filename"], "ref": ref})
    if not res["outputs"]:
        lines.append("No output files were produced (does the workflow have a Save/Preview node?).")
    lines.append("Use view_image / view_video on these refs to check the result.")
    return ToolResult("\n".join(lines), display=display)


# ================================================================ nodes / models / templates / hub
def _score(text: str, tokens: list[str]) -> int:
    t = text.lower()
    return sum(3 if tok in t.split() else 1 for tok in tokens if tok in t)


@tool("search_nodes", "Search installed ComfyUI node types by name, category or description.",
      {"query": {"type": "string"}, "limit": {"type": "integer"}}, ["query"])
async def t_search_nodes(ctx, a):
    info = await ops.object_info()
    toks = a["query"].lower().split()
    scored = []
    for k, v in info.items():
        s = _score(f"{k} {v.get('display_name', '')} {v.get('category', '')} {v.get('description', '')}", toks)
        if s:
            scored.append((s, k, v))
    scored.sort(key=lambda x: -x[0])
    lines = [f"{k}  [{v.get('category')}]  {clip(v.get('description') or v.get('display_name') or '', 110)}"
             for _, k, v in scored[: int(a.get("limit") or 25)]]
    return ToolResult("\n".join(lines) or "No matching nodes.")


@tool("get_node_info", "Exact inputs (with types, defaults, ranges, valid options) and outputs of a node type.",
      {"class_type": {"type": "string"}}, ["class_type"])
async def t_get_node_info(ctx, a):
    info = await ops.object_info()
    n = info.get(a["class_type"])
    if not n:
        return err(f"Unknown node '{a['class_type']}'. Try search_nodes.")
    lines = [f"{a['class_type']} — {n.get('display_name')} [{n.get('category')}]", n.get("description") or ""]
    dotted = False
    for name, typ, opts, req in ops.input_specs(info, a["class_type"], doc=True):
        dotted = dotted or "." in name
        if isinstance(typ, list):
            d = f"one of {typ[:30]}{'…' if len(typ) > 30 else ''}"
        elif typ == "COMBO" and opts.get("options"):
            d = f"one of {opts['options'][:30]}"
        else:
            d = typ
        extra = {k: v for k, v in opts.items() if k in ("default", "min", "max", "step", "multiline")}
        cond = "".join(f"  ({opts[k]})" if k == "note" else f"  (only when {opts[k]}; then required)" for k in ("when", "note") if opts.get(k))
        lines.append(f"  {'*' if req else ' '} {name}: {d} {extra if extra else ''}".rstrip() + cond)
    outs = n.get("output", [])
    names = n.get("output_name", outs)
    lines.append("  outputs: " + ", ".join(f"[{i}] {names[i] if i < len(names) else o}:{o if isinstance(o, str) else 'COMBO'}" for i, o in enumerate(outs)))
    lines.append("  (* = required; inputs of type like MODEL/LATENT/IMAGE must be linked as [\"node_id\", slot])")
    if dotted:
        lines.append("  (names containing dots are literal input keys: write them exactly like that in the node's inputs, "
                     "e.g. {\"mode\": \"a\", \"mode.strength\": 0.5}; never nest them as objects)")
    return ToolResult(clip("\n".join(lines), 9000))


@tool("list_models",
      "List model files installed on the server. Without `folder`, lists model folder types (checkpoints, loras, vae, diffusion_models, text_encoders...). "
      "With `folder`, lists files in it. Use this to choose valid model names for loader nodes.",
      {"folder": {"type": "string"}, "search": {"type": "string"}})
async def t_list_models(ctx, a):
    try:
        if not a.get("folder"):
            return ToolResult(", ".join(await ops.get_json("/models")))
        files = await ops.get_json(f"/models/{urllib.parse.quote(a['folder'], safe='')}")
    except Exception as e:
        return err(f"Could not list models: {e}")
    q = (a.get("search") or "").lower()
    files = [f for f in files if q in f.lower()]
    return ToolResult("\n".join(files[:300]) or "No models found.")


NON_MODEL_FOLDERS = {"custom_nodes", "configs", "classifiers"}   # registered in folder_paths but not model weights


@tool("delete_model", "Permanently delete a model file from the server's models folder (folder + filename from list_models). Cannot be undone.",
      {"folder": {"type": "string"}, "filename": {"type": "string"}}, ["folder", "filename"])
async def t_delete_model(ctx, a):
    if not _setting("allow_delete_models", False):
        return err("Deleting models is disabled in Settings > Security.")
    import folder_paths  # type: ignore
    folder, fn = a["folder"], a["filename"]
    if folder in NON_MODEL_FOLDERS or folder not in (folder_paths.folder_names_and_paths or {}):
        return err(f"Unknown model folder '{folder}'. Only model folders (checkpoints, loras, vae, ...) are allowed.")
    for base in folder_paths.get_folder_paths(folder):
        root = Path(base).resolve()
        p = root / fn
        folder_real = p.parent.resolve()   # the name itself is not resolved: deleting a link removes the link, not the file it points to
        if p.name not in ("", ".", "..") and (folder_real == root or root in folder_real.parents) and (p.is_file() or p.is_symlink()):
            size = p.stat().st_size if p.exists() else 0
            p.unlink()
            return ToolResult(f"Deleted {folder}/{fn} ({size / 1e6:.0f} MB).")
    return err(f"{folder}/{fn} not found.")


@tool("search_templates",
      "Search ComfyUI's built-in example workflow templates (text-to-image, image edit, video, audio...). Load one with read_workflow name='template:<name>'.",
      {"query": {"type": "string"}, "limit": {"type": "integer"}}, ["query"])
async def t_search_templates(ctx, a):
    toks = a["query"].lower().split()
    idx = ops.template_index()
    if not idx:
        return err("Built-in templates are not installed on this server.")
    scored = []
    for t in idx:
        s = _score(f"{t['name']} {t['title']} {t['description']} {' '.join(t['tags'])} {' '.join(t['models'])}", toks)
        if s:
            scored.append((s, t))
    scored.sort(key=lambda x: -x[0])
    lines = [f"template:{t['name']} — {t['title']} [{t['mediaType']}] {clip(t['description'], 140)}"
             for _, t in scored[: int(a.get("limit") or 12)]]
    return ToolResult("\n".join(lines) or "No templates matched.")


_hub_cache: dict[str, Any] = {"t": 0, "urls": []}


async def _hub_urls() -> list[str]:
    if time.time() - _hub_cache["t"] < 86400 and _hub_cache["urls"]:
        return _hub_cache["urls"]
    async with aiohttp.ClientSession(headers={"User-Agent": UA}, timeout=aiohttp.ClientTimeout(total=60)) as s:
        async with s.get("https://comfy.org/sitemap-hub.xml") as r:
            xml = await r.text()
    urls = [u for u in re.findall(r"<loc>([^<]+)</loc>", xml) if "/hub/workflows/" in u and not re.search(r"/(ar|es|fr|ja|ko|zh|ru|pt|de|tr|it)/", u)]
    _hub_cache.update(t=time.time(), urls=urls)
    return urls


@tool("search_comfy_hub",
      "Search the public ComfyUI Hub (comfy.org/hub/workflows) for community workflows. Returns page URLs; open one with fetch_url to read its description/requirements, "
      "or look for a downloadable workflow JSON link on the page.",
      {"query": {"type": "string"}, "limit": {"type": "integer"}}, ["query"])
async def t_search_hub(ctx, a):
    try:
        urls = await _hub_urls()
    except Exception as e:
        return err(f"Hub unavailable: {e}")
    toks = [t for t in re.split(r"\W+", a["query"].lower()) if t]
    scored = []
    for u in urls:
        slug = u.rstrip("/").rsplit("/", 1)[-1]
        slug = re.sub(r"-[0-9a-f]{12}$", "", slug)
        words = slug.split("-")
        s = sum(2 if tok in words else 1 for tok in toks if tok in slug)
        if s and all(any(tok in w for w in words) for tok in toks[:2]):
            scored.append((s, u, slug.replace("-", " ")))
    scored.sort(key=lambda x: -x[0])
    lines = [f"{title}\n  {u}" for _, u, title in scored[: int(a.get("limit") or 10)]]
    return ToolResult("\n".join(lines) or "No hub workflows matched; try different keywords or search_templates.")


# ================================================================ files & media
@tool("list_files", "List files in a directory inside the ComfyUI input, output or temp folders (e.g. 'output', 'input/sub').",
      {"path": {"type": "string"}}, ["path"])
async def t_list_files(ctx, a):
    d = ops.comfy_dirs()
    raw = (a["path"] or "").strip()
    if raw in ("input", "output", "temp"):
        p = d[raw]
    else:
        p = Path(raw).expanduser()
        if not p.is_absolute():
            first, _, rest = raw.replace("\\", "/").partition("/")
            p = d[first] / rest if first in ("input", "output", "temp") else d["output"] / raw
    p = p.resolve()
    if not is_servable(p):
        return err("Only the ComfyUI input, output and temp folders can be listed.")
    if not p.is_dir():
        return err(f"Not a directory: {p}")
    entries = sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))
    lines = [f"{'[dir] ' if e.is_dir() else ''}{e.name}" + ("" if e.is_dir() else f"  ({e.stat().st_size} bytes)" if e.exists() else "  (broken link)")
             for e in entries[:300]]
    return ToolResult(f"{p}\n" + "\n".join(lines))


@tool("copy_to_input",
      "Copy a file you already have (a generated result like 'output:name.png', an attachment, or a file in input/output/temp) into ComfyUI's input folder "
      "so LoadImage/LoadVideo/LoadAudio nodes can use it. Returns the input filename to put in the node. Use this instead of downloading your own files by URL.",
      {"path": {"type": "string"}, "filename": {"type": "string"}}, ["path"])
async def t_copy_to_input(ctx, a):
    p = resolve_ref((a["path"] or "").strip(), ctx.conv_id)
    if not p or not p.is_file():
        return err(f"File not found or not accessible: {a['path']} (use list_files, or a ref like 'output:name.png').")
    dest_dir = ops.comfy_dirs()["input"]
    if dest_dir.resolve() in p.resolve().parents:
        return ToolResult(f"Already in the input folder. Use input filename '{p.resolve().relative_to(dest_dir.resolve()).as_posix()}'.")
    name = store.safe_name(a.get("filename") or p.name)
    dest = dest_dir / name
    def copy() -> Path:
        import filecmp

        d = dest
        if d.exists() and not filecmp.cmp(d, p, shallow=False):
            d = dest_dir / f"{uuid.uuid4().hex[:6]}_{name}"
        if not d.exists():
            shutil.copyfile(p, d)
        return d

    dest = await asyncio.to_thread(copy)
    return ToolResult(f"Copied to the input folder. Use input filename '{dest.name}' in LoadImage/LoadVideo/LoadAudio nodes ({dest.stat().st_size} bytes).")


@tool("read_file", "Read a text file (attachment name, 'output:<path>', or a path). Use offset/limit (characters) to page.",
      {"path": {"type": "string"}, "offset": {"type": "integer"}, "limit": {"type": "integer"}}, ["path"])
async def t_read_file(ctx, a):
    try:
        p = await resolve_media_arg(ctx, a["path"])
    except Exception as e:
        return err(str(e))
    size = p.stat().st_size
    with open(p, "rb") as f:
        binary = b"\x00" in f.read(4096)
    if binary:
        return err(f"{p.name} looks binary ({size} bytes). Use view_image/view_video for media.")
    if size > 50_000_000:
        return err(f"{p.name} is too large to read ({size} bytes).")
    text = (await asyncio.to_thread(p.read_bytes)).decode("utf-8", "replace")
    off, lim = max(0, int(a.get("offset") or 0)), max(1, min(int(a.get("limit") or MAX_TEXT), 4 * MAX_TEXT))
    chunk = text[off: off + lim]
    tail = f"\n… [{len(text) - off - lim} more chars; call again with offset={off + lim}]" if off + lim < len(text) else ""
    return ToolResult(chunk + tail)


_CROP = {"type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4,
         "description": "Region to look at: [x0, y0, x1, y1] as fractions 0-1 of the width/height (e.g. [0.5, 0, 1, 0.5] = top-right quarter); values above 1 are pixels of the original. Use it to zoom in on detail."}
_EDGE = {"type": "integer", "description": f"Longest side in pixels sent to you (64-{media.MAX_IMAGE_EDGE_LIMIT}). Default 1280 for images, 768 for video frames. Raise for fine detail, lower to save tokens."}
_QUAL = {"type": "integer", "description": "JPEG quality 1-100 (default 88 for images, 85 for video frames). Transparent PNGs are sent lossless."}


@tool("view_image",
      "Look at an image: an attachment name, a workflow output ref like 'output:file.png', a path, or an http(s) URL. By default it is shrunk to 1280px on the long side; "
      "use max_edge (up to 4096) for full detail, crop to zoom into a region at higher effective resolution, and quality to trade size for fidelity. The result states the original and sent sizes.",
      {"path": {"type": "string"}, "max_edge": _EDGE, "quality": _QUAL, "crop": _CROP}, ["path"])
async def t_view_image(ctx, a):
    try:
        p = await resolve_media_arg(ctx, a["path"], ".jpg")
        edge, qual, crop = media.clamp_edge(a.get("max_edge")), media.clamp_quality(a.get("quality")), media.parse_crop(a.get("crop"))
        _, _, orig, sent = await asyncio.to_thread(media.image_to_b64_info, p, edge, qual, crop)  # validate + measure
    except Exception as e:
        return err(f"Could not open image: {e}")
    note = f"Image {p.name} attached below: original {orig[0]}x{orig[1]}" + (f", cropped {crop}" if crop else "") + f", sent at {sent[0]}x{sent[1]} (max_edge {edge}, quality {qual})."
    return ToolResult(note, attach=[{"kind": "image", "path": str(p), "max_edge": edge, "quality": qual, **({"crop": crop} if crop else {})}])


@tool("display_result",
      "Present finished results to the user in the chat (images, videos, audio, 3D/other files). Call this at the end of the task with every file the user should see. "
      "Generated files are otherwise tucked inside collapsed tool details. Each item: an output ref like 'output:file.png', attachment name, path or URL.",
      {"items": {"type": "array", "items": {"type": "object", "properties": {
          "path": {"type": "string"}, "type": {"type": "string", "enum": ["image", "video", "audio", "file"]},
          "caption": {"type": "string"}}, "required": ["path"]}}}, ["items"])
async def t_display_result(ctx, a):
    out, notes = [], []
    for it in a.get("items") or []:
        if isinstance(it, str):
            it = {"path": it}
        try:
            p = await resolve_media_arg(ctx, it["path"])
        except Exception as e:
            return err(f"Could not open {it.get('path')}: {e}")
        if not is_servable(p):
            return err(f"Cannot display {it['path']}: not inside the ComfyUI folders.")
        kind = it.get("type") or store.kind_for(p.name)
        out.append({"kind": kind if kind in ("image", "video", "audio") else "file", "url": media_url(str(p)), "name": p.name,
                    "caption": (it.get("caption") or "")[:300]})
        notes.append(p.name)
    if not out:
        return err("No items given.")
    return ToolResult("Shown to the user: " + ", ".join(notes), present=out)


@tool("view_video",
      "Watch a video (attachment, workflow output ref, path or URL). Sends the whole video natively when the model supports it, otherwise evenly spaced frames "
      "(or exact timestamps via `at`). In frame mode, max_edge/quality/crop control each frame's detail (default 768px) so you can zoom into a region at specific times. "
      "Also returns duration/resolution/fps metadata. Audio is not transcribed.",
      {"path": {"type": "string"}, "mode": {"type": "string", "enum": ["auto", "frames", "native"]},
       "max_frames": {"type": "integer"}, "at": {"type": "array", "items": {"type": "number"}},
       "max_edge": _EDGE, "quality": _QUAL, "crop": _CROP}, ["path"])
async def t_view_video(ctx, a):
    try:
        p = await resolve_media_arg(ctx, a["path"], ".mp4")
        meta = await media.probe(p)
    except Exception as e:
        return err(f"Could not open video: {e}")
    mode = a.get("mode") or "auto"
    custom = any(a.get(k) for k in ("max_edge", "quality", "crop"))
    native_ok = ctx.endpoint.get("supports_video") and ctx.endpoint["api_format"] != "anthropic"
    if mode == "native" and not native_ok:
        mode = "frames"
    if mode == "auto":
        mode = "native" if native_ok and not a.get("at") and not custom else "frames"
    head = f"Video {p.name}: {json.dumps(meta)}"
    if mode == "native":
        return ToolResult(head + "\nWhole video attached natively below.", attach=[{"kind": "video", "path": str(p)}])
    try:
        edge, qual, crop = media.clamp_edge(a.get("max_edge"), 768), media.clamp_quality(a.get("quality"), 85), media.parse_crop(a.get("crop"))
        frames = await media.sample_frames(p, max_frames=int(a.get("max_frames") or 8), at=[float(t) for t in _as_list(a.get("at"))], max_edge=edge, quality=qual, crop=crop)
    except Exception as e:
        return err(f"Could not extract frames: {e}")
    if not frames:
        return err("No frames could be extracted (are the requested times inside the video?).")
    fdir = scratch_dir("frames")
    attach, labels = [], []
    import base64

    for _mime, b64, t in frames:
        fp = fdir / f"{uuid.uuid4().hex[:10]}.jpg"
        fp.write_bytes(base64.b64decode(b64))
        attach.append({"kind": "image", "path": str(fp), "label": f"t={t:.1f}s", "max_edge": edge, "quality": max(qual, 90)})
        labels.append(f"{t:.1f}s")
    return ToolResult(f"{head}\n{len(frames)} frames attached below at: {', '.join(labels)}.", attach=attach)


# ================================================================ image editing
_ISRC = {"type": "string", "description": "Image to edit: an output ref like 'output:pic.png', an attachment name, a path or a URL."}
_INAME = {"type": "string", "description": "Name for the new file. Its extension picks the format (.png, .jpg, .webp); default keeps the source format."}
_IMG_FMT = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".webp": "WEBP"}
_MAX_SIDE = 16384


def _color(c: Any, alpha: bool):
    """A fill colour ('white', '#202020', 'transparent') in the image's mode."""
    from PIL import ImageColor

    c = (c or "").strip() or ("transparent" if alpha else "white")
    if c.lower() == "transparent":
        return (0, 0, 0, 0)
    return ImageColor.getcolor(c, "RGBA")


def _load_image(p: Path):
    from PIL import Image

    with Image.open(p) as im:
        return media.load_image(im)   # camera rotation baked in, so pixel coordinates match what view_image shows


def _save_image(im, src: Path, filename: str | None, suffix: str, quality: Any = None) -> Path:
    if max(im.size) > _MAX_SIDE or min(im.size) < 1:
        raise ValueError(f"the result would be {im.size[0]}x{im.size[1]}; sides must be 1-{_MAX_SIDE}px")
    ext = Path(filename).suffix.lower() if filename else ""
    if ext not in _IMG_FMT:
        ext = src.suffix.lower() if src.suffix.lower() in _IMG_FMT else ".png"
    if _IMG_FMT[ext] == "JPEG" and im.mode == "RGBA":   # JPEG has no transparency: flatten onto white
        from PIL import Image

        bg = Image.new("RGB", im.size, "white")
        bg.paste(im, mask=im.getchannel("A"))
        im = bg
    dest = _edit_dest(filename or f"{src.stem}_{suffix}", ext)
    kw = {"quality": media.clamp_quality(quality, 95)} if _IMG_FMT[ext] in ("JPEG", "WEBP") else {}
    im.save(dest, _IMG_FMT[ext], **kw)
    return dest


async def _image_edit(ctx: ToolContext, a: dict[str, Any], suffix: str, fn, what: str) -> ToolResult:
    """Open a["path"], apply fn(image) -> (image, note) off the event loop, save a new file and report it."""
    try:
        p = await resolve_media_arg(ctx, (a.get("path") or "").strip(), ".png")

        def work():
            im = _load_image(p)
            out, note = fn(im)
            return im.size, out.size, note, _save_image(out, p, a.get("filename"), suffix, a.get("quality"))

        before, after, note, dest = await asyncio.to_thread(work)
    except Exception as e:
        return err(f"Could not {what} the image: {e}")
    return _image_result(dest, f"{note} {p.name} ({before[0]}x{before[1]}) -> {after[0]}x{after[1]}:")


def _image_result(dest: Path, head: str) -> ToolResult:
    ref = ref_for_path(dest) or str(dest)
    text = (f"{head}\n- {ref}  ({dest.stat().st_size} bytes)\nSaved in the output folder and attached below so you can check it. "
            "Use display_result to show it to the user, or copy_to_input to feed it into a workflow.")
    return ToolResult(text, attach=[{"kind": "image", "path": str(dest)}],
                      display=[{"kind": "image", "url": media_url(ref), "name": dest.name, "ref": ref}])


@tool("crop_image",
      "Cut a rectangle out of an image and save it as a new image. box is [x0, y0, x1, y1] measured from the top-left: fractions 0-1 of the width/height "
      "(e.g. [0, 0, 0.5, 1] = left half), or pixels when any value is above 1. The original is untouched.",
      {"path": _ISRC, "box": {"type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4}, "filename": _INAME}, ["path", "box"])
async def t_crop_image(ctx, a):
    def fn(im):
        v = media.parse_crop(a.get("box"))
        if not v:
            raise ValueError("box must be [x0, y0, x1, y1]")
        w, h = im.size
        if max(v) <= 1:
            v = [v[0] * w, v[1] * h, v[2] * w, v[3] * h]
        x0, y0, x1, y1 = (round(n) for n in v)
        x0, y0, x1, y1 = max(0, x0), max(0, y0), min(w, x1), min(h, y1)
        if x1 <= x0 or y1 <= y0:
            raise ValueError(f"the box is empty or outside the {w}x{h} image")
        return im.crop((x0, y0, x1, y1)), f"Cropped to pixels [{x0}, {y0}, {x1}, {y1}]."
    return await _image_edit(ctx, a, "crop", fn, "crop")


@tool("resize_image",
      "Scale an image to a new size and save it as a new image. Give width and/or height in pixels (one alone keeps the proportions), or scale (e.g. 0.5, 2). "
      "With both width and height, fit decides what happens when the shape differs: 'contain' fits inside without distortion (result may be smaller on one side), "
      "'cover' fills the size and crops the overflow from the centre, 'pad' fits inside and fills the rest with pad_color, 'stretch' distorts. Default 'contain'.",
      {"path": _ISRC, "width": {"type": "integer"}, "height": {"type": "integer"}, "scale": {"type": "number"},
       "fit": {"type": "string", "enum": ["contain", "cover", "pad", "stretch"]},
       "pad_color": {"type": "string", "description": "For fit 'pad': a colour name, '#rrggbb' or 'transparent'. Default white."},
       "multiple_of": {"type": "integer", "description": "Round the final width and height down to a multiple of this (e.g. 16 for models that need it)."},
       "filename": _INAME}, ["path"])
async def t_resize_image(ctx, a):
    def fn(im):
        from PIL import Image, ImageOps

        w, h = im.size
        tw, th, sc = a.get("width"), a.get("height"), a.get("scale")
        fit = a.get("fit") or "contain"
        if sc and not (tw or th):
            tw, th, fit = round(w * float(sc)), round(h * float(sc)), "stretch"
        elif tw and not th:
            th, fit = round(h * int(tw) / w), "stretch"
        elif th and not tw:
            tw, fit = round(w * int(th) / h), "stretch"
        elif not (tw and th):
            raise ValueError("give width, height or scale")
        tw, th = int(tw), int(th)
        m = int(a.get("multiple_of") or 1)
        if m > 1:
            tw, th = max(m, tw - tw % m), max(m, th - th % m)
        if not (1 <= tw <= _MAX_SIDE and 1 <= th <= _MAX_SIDE):
            raise ValueError(f"target size {tw}x{th} is out of range (1-{_MAX_SIDE}px per side)")
        R = Image.LANCZOS
        if fit == "stretch":
            out = im.resize((tw, th), R)
        elif fit == "cover":
            out = ImageOps.fit(im, (tw, th), R)
        elif fit == "pad":
            col = _color(a.get("pad_color"), im.mode == "RGBA")
            if col[3] < 255:
                im = im.convert("RGBA")
            out = ImageOps.pad(im, (tw, th), R, color=col if im.mode == "RGBA" else col[:3])
        else:
            out = ImageOps.contain(im, (tw, th), R)
            if m > 1 and (out.width % m or out.height % m):   # the fitted side is rarely a multiple: round it down as promised
                out = im.resize((max(m, out.width - out.width % m), max(m, out.height - out.height % m)), R)
        return out, f"Resized ({fit})."
    return await _image_edit(ctx, a, "resized", fn, "resize")


@tool("rotate_image",
      "Rotate and/or mirror an image and save it as a new image. degrees turns it clockwise (90, 180, 270 are lossless; other angles enlarge the canvas and fill the corners with fill_color). "
      "flip mirrors it: 'horizontal' swaps left and right, 'vertical' swaps top and bottom. The flip is applied before the rotation.",
      {"path": _ISRC, "degrees": {"type": "number"}, "flip": {"type": "string", "enum": ["horizontal", "vertical"]},
       "fill_color": {"type": "string", "description": "Corner fill for angles that are not a multiple of 90: a colour name, '#rrggbb' or 'transparent'. Default white."},
       "filename": _INAME}, ["path"])
async def t_rotate_image(ctx, a):
    def fn(im):
        from PIL import Image

        deg, flip = float(a.get("degrees") or 0) % 360, a.get("flip")
        if flip not in (None, "", "horizontal", "vertical"):
            raise ValueError("flip must be 'horizontal' or 'vertical' (omit it for no flip)")
        if not deg and not flip:
            raise ValueError("give degrees and/or flip")
        if flip:
            im = im.transpose(Image.FLIP_LEFT_RIGHT if flip == "horizontal" else Image.FLIP_TOP_BOTTOM)
        if deg in (90, 180, 270):   # PIL's transpose constants are counter-clockwise
            im = im.transpose({90: Image.ROTATE_270, 180: Image.ROTATE_180, 270: Image.ROTATE_90}[deg])
        elif deg:
            col = _color(a.get("fill_color"), im.mode == "RGBA")
            if col[3] < 255:
                im = im.convert("RGBA")
            im = im.rotate(-deg, resample=Image.BICUBIC, expand=True, fillcolor=col if im.mode == "RGBA" else col[:3])
        return im, "Edited (" + ", ".join(x for x in (f"flipped {flip}" if flip else "", f"rotated {deg:g}° clockwise" if deg else "") if x) + ")."
    return await _image_edit(ctx, a, "rotated", fn, "rotate")


@tool("pad_image",
      "Add empty space around an image (extend the canvas) and save it as a new image, e.g. to make room for outpainting or to reach an exact size. "
      "Give pixels to add per side, or a target width/height to centre the image on. The picture itself is not scaled.",
      {"path": _ISRC, "left": {"type": "integer"}, "right": {"type": "integer"}, "top": {"type": "integer"}, "bottom": {"type": "integer"},
       "width": {"type": "integer", "description": "Target canvas width (image centred); used instead of left/right."},
       "height": {"type": "integer", "description": "Target canvas height (image centred); used instead of top/bottom."},
       "color": {"type": "string", "description": "Fill: a colour name, '#rrggbb' or 'transparent'. Default white (transparent for images that already have transparency)."},
       "filename": _INAME}, ["path"])
async def t_pad_image(ctx, a):
    def fn(im):
        from PIL import Image

        w, h = im.size
        l, r, t, b = (max(0, int(a.get(k) or 0)) for k in ("left", "right", "top", "bottom"))
        if a.get("width"):
            if int(a["width"]) < w:
                raise ValueError(f"target width {a['width']} is smaller than the image ({w}); use crop_image or resize_image")
            l = (int(a["width"]) - w) // 2
            r = int(a["width"]) - w - l
        if a.get("height"):
            if int(a["height"]) < h:
                raise ValueError(f"target height {a['height']} is smaller than the image ({h}); use crop_image or resize_image")
            t = (int(a["height"]) - h) // 2
            b = int(a["height"]) - h - t
        if not (l or r or t or b):
            raise ValueError("nothing to add: give left/right/top/bottom or a larger width/height")
        if w + l + r > _MAX_SIDE or h + t + b > _MAX_SIDE:
            raise ValueError(f"the result would exceed {_MAX_SIDE}px")
        col = _color(a.get("color"), im.mode == "RGBA")
        if col[3] < 255:
            im = im.convert("RGBA")
        out = Image.new(im.mode, (w + l + r, h + t + b), col if im.mode == "RGBA" else col[:3])
        out.paste(im, (l, t))
        return out, f"Padded (left {l}, right {r}, top {t}, bottom {b}); the original sits at pixels [{l}, {t}, {l + w}, {t + h}]."
    return await _image_edit(ctx, a, "padded", fn, "pad")


@tool("join_images",
      "Combine two or more images into one, side by side or stacked (e.g. a before/after comparison or a reference sheet). "
      "Images are scaled to the same height (horizontal) or width (vertical) as the first one, without distortion.",
      {"paths": {"type": "array", "items": {"type": "string"}, "description": "Images in order (refs, attachment names, paths or URLs)."},
       "direction": {"type": "string", "enum": ["horizontal", "vertical"], "description": "Default horizontal (left to right)."},
       "gap": {"type": "integer", "description": "Pixels of space between images (default 0)."},
       "color": {"type": "string", "description": "Gap colour: a colour name, '#rrggbb' or 'transparent'. Default white."},
       "filename": _INAME}, ["paths"])
async def t_join_images(ctx, a):
    try:
        refs = [r for r in a.get("paths") or [] if r]
        if len(refs) < 2:
            return err("Give at least two images to join.")
        if len(refs) > 30:
            return err("Too many images at once (max 30).")
        srcs = [await resolve_media_arg(ctx, r.strip(), ".png") for r in refs]

        def work():
            from PIL import Image

            ims = [_load_image(p) for p in srcs]
            horiz, gap = (a.get("direction") or "horizontal") != "vertical", max(0, int(a.get("gap") or 0))
            w0, h0 = ims[0].size
            long_ = sum(round(im.size[0] * h0 / im.size[1]) if horiz else round(im.size[1] * w0 / im.size[0]) for im in ims) + gap * (len(ims) - 1)
            if max(long_, w0, h0) > _MAX_SIDE:   # checked before any resizing allocates the pixels
                raise ValueError(f"the result would be {long_ if horiz else w0}x{h0 if horiz else long_}; the limit is {_MAX_SIDE}px per side. Resize the images first.")
            ims = [im if (im.size[1] == h0 if horiz else im.size[0] == w0) else
                   im.resize((max(1, round(im.size[0] * h0 / im.size[1])), h0) if horiz else (w0, max(1, round(im.size[1] * w0 / im.size[0]))), Image.LANCZOS)
                   for im in ims]
            alpha = any(im.mode == "RGBA" for im in ims)
            col = _color(a.get("color"), False)
            alpha = alpha or col[3] < 255
            long_ = sum(im.size[0 if horiz else 1] for im in ims) + gap * (len(ims) - 1)
            size = (long_, h0) if horiz else (w0, long_)
            out, pos = Image.new("RGBA" if alpha else "RGB", size, col if alpha else col[:3]), 0
            for im in ims:
                out.paste(im.convert(out.mode), (pos, 0) if horiz else (0, pos))
                pos += im.size[0 if horiz else 1] + gap
            return out.size, _save_image(out, srcs[0], a.get("filename"), "joined", a.get("quality"))

        size, dest = await asyncio.to_thread(work)
    except Exception as e:
        return err(f"Could not join the images: {e}")
    return _image_result(dest, f"Joined {len(srcs)} images into {size[0]}x{size[1]}:")


@tool("convert_image",
      "Save an image in another format (png, jpg or webp) as a new file, optionally with a quality setting to make it smaller. "
      "JPG has no transparency, so transparent areas become white.",
      {"path": _ISRC, "format": {"type": "string", "enum": ["png", "jpg", "webp"]},
       "quality": {"type": "integer", "description": "1-100 for jpg/webp (default 95). Lower is smaller and blurrier."}, "filename": {"type": "string"}}, ["path", "format"])
async def t_convert_image(ctx, a):
    fmt = (a.get("format") or "").lower().lstrip(".")
    fmt = "jpg" if fmt == "jpeg" else fmt
    if fmt not in ("png", "jpg", "webp"):
        return err("format must be png, jpg or webp.")
    stem = _stem(a.get("filename") or Path((a.get("path") or "image").split(":")[-1]).name)
    return await _image_edit(ctx, {**a, "filename": f"{stem}.{fmt}"}, "converted", lambda im: (im, f"Converted to {fmt}."), "convert")


# ================================================================ video editing
_SRC = {"type": "string", "description": "Video to edit: an output ref like 'output:clip.mp4', an attachment name, or a path."}


_MEDIA_EXT = {".mp4", ".webm", ".mov", ".mkv", ".avi", ".gif", ".png", ".jpg", ".jpeg", ".webp", ".bmp", *media.AUDIO_CODECS}


def _stem(name: str) -> str:
    """The name without a media extension. Other dots stay: 'wan2.2_00001_' is a complete name, not 'wan2' + '.2_00001_'."""
    return Path(name).stem if Path(name).suffix.lower() in _MEDIA_EXT else Path(name).name


def _edit_dest(name: str, ext: str = ".mp4") -> Path:
    """A fresh path in ComfyUI's output/edits folder (never overwrites)."""
    d = ops.comfy_dirs()["output"] / "edits"
    d.mkdir(parents=True, exist_ok=True)
    stem = store.safe_name(_stem(name))[:80] or "video"
    p, n = d / f"{stem}{ext}", 1
    while p.exists():
        n += 1
        p = d / f"{stem}_{n}{ext}"
    return p


def _frame_arg(a: dict[str, Any], frame_key: str, sec_key: str, info: dict[str, Any], default: int) -> int:
    """A frame number from either a frame argument or a seconds argument."""
    if a.get(frame_key) is not None:
        return int(a[frame_key])
    if a.get(sec_key) is not None:
        return media.frame_at(info, float(a[sec_key]))
    return default


def _vdesc(info: dict[str, Any]) -> str:
    return f"{info['frames']} frames, {info['fps']:.3g} fps, {media.frame_time(info, info['frames']):.2f}s, {info['width']}x{info['height']}, {'with' if info['audio'] else 'no'} audio"


async def _edited(paths: list[Path], head: str) -> ToolResult:
    lines, display = [head], []
    for p in paths:
        ref = ref_for_path(p) or str(p)
        if store.kind_for(p.name) == "video":
            lines.append(f"- {ref}  ({_vdesc(await media.video_info(p))})")
        elif store.kind_for(p.name) == "audio":
            lines.append(f"- {ref}  ({_adesc(await media.audio_info(p))})")
        else:
            lines.append(f"- {ref}")
        display.append({"kind": store.kind_for(p.name), "url": media_url(ref), "name": p.name, "ref": ref})
    lines.append("These are saved in the output folder. Use display_result to show them to the user, or copy_to_input to feed one into a workflow.")
    return ToolResult("\n".join(lines), display=display)


async def _open_video(ctx: ToolContext, ref: str) -> tuple[Path, dict[str, Any]]:
    p = await resolve_media_arg(ctx, (ref or "").strip(), ".mp4")
    return p, await media.video_info(p)


@tool("split_video",
      "Cut a video into consecutive parts at exact frame numbers (or times). Frame numbers are 0-based and each split point is the first frame of the next part: "
      "at_frames [48] on a 120-frame video gives frames 0-47 and 48-119. Audio is split along with it. Parts are re-encoded at high quality and saved as new files; the original is untouched.",
      {"path": _SRC, "at_frames": {"type": "array", "items": {"type": "integer"}, "description": "Split points as frame numbers."},
       "at_seconds": {"type": "array", "items": {"type": "number"}, "description": "Split points as times in seconds (used if at_frames is not given)."},
       "filename": {"type": "string", "description": "Base name for the parts (default: the source name). '_part1', '_part2'… is appended."}}, ["path"])
async def t_split_video(ctx, a):
    try:
        p, info = await _open_video(ctx, a["path"])
        pts = [int(x) for x in _as_list(a.get("at_frames"))] or [media.frame_at(info, float(x)) for x in _as_list(a.get("at_seconds"))]
        pts = sorted(set(pts))
        if not pts:
            return err("Give at least one split point in at_frames or at_seconds.")
        if pts[0] <= 0 or pts[-1] >= info["frames"]:
            return err(f"Split points must be between 1 and {info['frames'] - 1}: the video has {_vdesc(info)}.")
        bounds = [0] + pts + [info["frames"]]
        base, out = _stem(a.get("filename") or p.name), []
        for i in range(len(bounds) - 1):
            await ctx.progress({"stage": "running", "title": f"Writing part {i + 1} of {len(bounds) - 1}"})
            dest = _edit_dest(f"{base}_part{i + 1}")
            await media.cut_video(p, dest, bounds[i], bounds[i + 1], info)
            out.append(dest)
        return await _edited(out, f"Split {p.name} ({_vdesc(info)}) into {len(out)} parts at frame(s) {', '.join(map(str, pts))}:")
    except Exception as e:
        return err(f"Could not split the video: {e}")


@tool("trim_video",
      "Keep one section of a video and drop the rest. Give the first frame to keep and the frame to stop before (0-based; end is exclusive), or the same as times in seconds. "
      "Omit the start to keep from the beginning, omit the end to keep to the last frame. Saved as a new file; the original is untouched.",
      {"path": _SRC, "start_frame": {"type": "integer"}, "end_frame": {"type": "integer", "description": "First frame NOT kept."},
       "start_seconds": {"type": "number"}, "end_seconds": {"type": "number"}, "filename": {"type": "string"}}, ["path"])
async def t_trim_video(ctx, a):
    try:
        p, info = await _open_video(ctx, a["path"])
        start = _frame_arg(a, "start_frame", "start_seconds", info, 0)
        end = min(_frame_arg(a, "end_frame", "end_seconds", info, info["frames"]), info["frames"])
        if start < 0 or start >= end:
            return err(f"Nothing to keep: start frame {start}, end frame {end}. The video has {_vdesc(info)}.")
        if start == 0 and end == info["frames"]:
            return err("That range is the whole video; nothing to trim.")
        dest = _edit_dest(a.get("filename") or f"{p.stem}_trim")
        await media.cut_video(p, dest, start, end, info)
        return await _edited([dest], f"Kept frames {start}-{end - 1} of {p.name} ({_vdesc(info)}):")
    except Exception as e:
        return err(f"Could not trim the video: {e}")


@tool("join_videos",
      "Join two or more videos end to end, in the order given, into one new video. Clips of a different size or frame rate are fitted to the first clip "
      "(letterboxed, not stretched). Audio is kept only when every clip has audio.",
      {"paths": {"type": "array", "items": {"type": "string"}, "description": "Videos in playback order (refs, attachment names or paths)."},
       "filename": {"type": "string"}}, ["paths"])
async def t_join_videos(ctx, a):
    try:
        refs = [r for r in _as_list(a.get("paths")) if r]
        if len(refs) < 2:
            return err("Give at least two videos to join.")
        if len(refs) > 40:
            return err("Too many clips at once (max 40); join them in batches.")
        opened = [await _open_video(ctx, r) for r in refs]
        srcs, infos = [o[0] for o in opened], [o[1] for o in opened]
        dest = _edit_dest(a.get("filename") or f"{srcs[0].stem}_joined")
        audio = await media.concat_videos(srcs, dest, infos)
        note = "" if audio or not any(i["audio"] for i in infos) else " Audio was dropped because not every clip has audio."
        mixed = any((i["width"], i["height"], round(i["fps"], 2)) != (infos[0]["width"], infos[0]["height"], round(infos[0]["fps"], 2)) for i in infos)
        if mixed:
            note += " Clips differed in size or frame rate and were fitted to the first clip."
        return await _edited([dest], f"Joined {len(srcs)} videos ({sum(i['frames'] for i in infos)} source frames).{note}")
    except Exception as e:
        return err(f"Could not join the videos: {e}")


@tool("extract_video_frame",
      "Save one exact frame of a video as a PNG image (for example the last frame, to start the next clip from it). "
      "frame is 0-based; a negative number counts from the end (-1 is the last frame). The image is also attached so you can see it.",
      {"path": _SRC, "frame": {"type": "integer", "description": "Frame number (0-based, negative counts from the end). Default -1."},
       "seconds": {"type": "number", "description": "A time in seconds, used if frame is not given."}, "filename": {"type": "string"}}, ["path"])
async def t_extract_video_frame(ctx, a):
    try:
        p, info = await _open_video(ctx, a["path"])
        n = _frame_arg(a, "frame", "seconds", info, -1)
        if n < 0:
            n += info["frames"]
        if not 0 <= n < info["frames"]:
            return err(f"Frame out of range: the video has {_vdesc(info)} (valid frames 0-{info['frames'] - 1}).")
        dest = _edit_dest(a.get("filename") or f"{p.stem}_frame{n}", ".png")
        await media.extract_frame(p, dest, n)
        if not dest.exists():
            return err(f"Frame {n} could not be read from the video.")
        res = await _edited([dest], f"Saved frame {n} of {p.name} ({_vdesc(info)}):")
        res.attach = [{"kind": "image", "path": str(dest)}]
        return res
    except Exception as e:
        return err(f"Could not extract the frame: {e}")


# ================================================================ audio editing
_ASRC = {"type": "string", "description": "Audio to edit: an output ref like 'output:song.mp3', an attachment name, or a path. A video with sound works too (its soundtrack is used)."}
_ANAME = {"type": "string", "description": "Name for the new file. Its extension picks the format (.mp3, .wav, .flac, .ogg, .m4a, .opus); default keeps the source format (wav when the source is a video)."}


def _adesc(info: dict[str, Any]) -> str:
    return f"{info['duration']:.2f}s, {info['sample_rate']} Hz, {'mono' if info['channels'] == 1 else 'stereo' if info['channels'] == 2 else str(info['channels']) + ' channels'}"


async def _open_audio(ctx: ToolContext, ref: str) -> tuple[Path, dict[str, Any]]:
    p = await resolve_media_arg(ctx, (ref or "").strip(), ".mp3")
    return p, await media.audio_info(p)


def _audio_dest(src: Path, filename: Any, default_stem: str, fmt: Any = None) -> Path:
    name = str(filename or default_stem)
    ext = ("." + str(fmt).lower().lstrip(".")) if fmt else Path(name).suffix.lower()
    if ext not in media.AUDIO_CODECS:
        if fmt:
            raise ValueError(f"unsupported format {fmt!r}; use one of {', '.join(e[1:] for e in media.AUDIO_CODECS)}")
        ext = src.suffix.lower() if src.suffix.lower() in media.AUDIO_CODECS else ".wav"
    return _edit_dest(name, ext)


def _num(a: dict[str, Any], key: str, default: float = 0.0) -> float:
    return default if a.get(key) is None else float(a[key])


@tool("trim_audio",
      "Keep one section of an audio file and drop the rest, by start and end time in seconds. Omit the start to keep from the beginning, omit the end to keep to the end. "
      "Saved as a new file; the original is untouched.",
      {"path": _ASRC, "start_seconds": {"type": "number"}, "end_seconds": {"type": "number"}, "filename": _ANAME}, ["path"])
async def t_trim_audio(ctx, a):
    try:
        p, info = await _open_audio(ctx, a["path"])
        start, end = _num(a, "start_seconds"), min(_num(a, "end_seconds", info["duration"]), info["duration"])
        if start < 0 or start >= end:
            return err(f"Nothing to keep: start {start:g}s, end {end:g}s. The audio is {_adesc(info)}.")
        if start == 0 and end >= info["duration"]:
            return err("That range is the whole file; nothing to trim.")
        dest = _audio_dest(p, a.get("filename"), f"{p.stem}_trim")
        await media.cut_audio(p, dest, start, end)
        return await _edited([dest], f"Kept {start:g}s-{end:g}s of {p.name} ({_adesc(info)}):")
    except Exception as e:
        return err(f"Could not trim the audio: {e}")


@tool("split_audio",
      "Cut an audio file into consecutive parts at the given times in seconds: at_seconds [30] on a 90s file gives 0-30s and 30-90s. Parts are saved as new files; the original is untouched.",
      {"path": _ASRC, "at_seconds": {"type": "array", "items": {"type": "number"}, "description": "Split points in seconds."},
       "filename": {"type": "string", "description": "Base name for the parts (default: the source name). '_part1', '_part2'… is appended."}}, ["path", "at_seconds"])
async def t_split_audio(ctx, a):
    try:
        p, info = await _open_audio(ctx, a["path"])
        pts = sorted({float(x) for x in _as_list(a.get("at_seconds"))})
        if not pts:
            return err("Give at least one split point in at_seconds.")
        if pts[0] <= 0 or pts[-1] >= info["duration"]:
            return err(f"Split points must be inside the audio, which is {_adesc(info)}.")
        bounds = [0.0] + pts + [info["duration"]]
        named, out = str(a.get("filename") or p.name), []
        base, ext = _stem(named), Path(named).suffix if a.get("filename") and Path(named).suffix.lower() in media.AUDIO_CODECS else ""
        for i in range(len(bounds) - 1):
            await ctx.progress({"stage": "running", "title": f"Writing part {i + 1} of {len(bounds) - 1}"})
            dest = _audio_dest(p, f"{base}_part{i + 1}{ext}", "")
            await media.cut_audio(p, dest, bounds[i], bounds[i + 1])
            out.append(dest)
        return await _edited(out, f"Split {p.name} ({_adesc(info)}) into {len(out)} parts at {', '.join(f'{x:g}s' for x in pts)}:")
    except Exception as e:
        return err(f"Could not split the audio: {e}")


@tool("join_audio",
      "Join two or more audio files end to end, in the order given, into one new file. Optionally put silence between them. "
      "The result uses the first clip's sample rate and mono/stereo layout.",
      {"paths": {"type": "array", "items": {"type": "string"}, "description": "Audio files in playback order (refs, attachment names or paths)."},
       "gap_seconds": {"type": "number", "description": "Silence inserted between clips (default 0)."}, "filename": _ANAME}, ["paths"])
async def t_join_audio(ctx, a):
    try:
        refs = [r for r in _as_list(a.get("paths")) if r]
        if len(refs) < 2:
            return err("Give at least two audio files to join.")
        if len(refs) > 60:
            return err("Too many clips at once (max 60); join them in batches.")
        opened = [await _open_audio(ctx, r) for r in refs]
        srcs, infos = [o[0] for o in opened], [o[1] for o in opened]
        gap = max(0.0, min(_num(a, "gap_seconds"), 600.0))
        dest = _audio_dest(srcs[0], a.get("filename"), f"{srcs[0].stem}_joined")
        await media.concat_audio(srcs, dest, infos, gap)
        return await _edited([dest], f"Joined {len(srcs)} audio files" + (f" with {gap:g}s of silence between them" if gap else "") + ":")
    except Exception as e:
        return err(f"Could not join the audio: {e}")


@tool("mix_audio",
      "Play two or more audio files on top of each other in one new file (for example a voice over background music). Each track can have its own volume and start time. "
      "The result is as long as the longest track unless length is 'first' (cut or padded to the first track).",
      {"paths": {"type": "array", "items": {"type": "string"}, "description": "Tracks to layer (refs, attachment names or paths)."},
       "volumes_db": {"type": "array", "items": {"type": "number"}, "description": "Volume change per track in decibels, same order as paths (0 = unchanged, -12 = much quieter background). Default 0 for all."},
       "start_seconds": {"type": "array", "items": {"type": "number"}, "description": "When each track starts, same order as paths. Default 0 for all."},
       "length": {"type": "string", "enum": ["longest", "first"]}, "filename": _ANAME}, ["paths"])
async def t_mix_audio(ctx, a):
    try:
        refs = [r for r in _as_list(a.get("paths")) if r]
        if len(refs) < 2:
            return err("Give at least two audio files to mix.")
        if len(refs) > 16:
            return err("Too many tracks at once (max 16).")
        opened = [await _open_audio(ctx, r) for r in refs]
        srcs, infos = [o[0] for o in opened], [o[1] for o in opened]
        fill = lambda key: ([float(x) for x in _as_list(a.get(key))] + [0.0] * len(srcs))[:len(srcs)]
        vols, offs = [max(-60.0, min(v, 30.0)) for v in fill("volumes_db")], [max(0.0, o) for o in fill("start_seconds")]
        ends = [o + i["duration"] for o, i in zip(offs, infos)]
        length = ends[0] if a.get("length") == "first" else max(ends)
        dest = _audio_dest(srcs[0], a.get("filename"), f"{srcs[0].stem}_mix")
        await media.mix_audio(srcs, dest, infos, vols, offs, length)
        return await _edited([dest], f"Mixed {len(srcs)} tracks (volumes {', '.join(f'{v:+g} dB' for v in vols)}; starts {', '.join(f'{o:g}s' for o in offs)}):")
    except Exception as e:
        return err(f"Could not mix the audio: {e}")


@tool("adjust_audio",
      "Change how an audio file sounds: make it louder or quieter, even out its loudness, fade it in or out, or speed it up / slow it down without changing pitch. "
      "Any combination in one call. Saved as a new file; the original is untouched.",
      {"path": _ASRC, "volume_db": {"type": "number", "description": "Volume change in decibels (+6 is about twice as loud, -6 about half)."},
       "normalize": {"type": "boolean", "description": "Even out to a standard loudness (-16 LUFS). Good for quiet or uneven recordings."},
       "fade_in_seconds": {"type": "number"}, "fade_out_seconds": {"type": "number"},
       "speed": {"type": "number", "description": "Playback speed, 0.5-2.0 (1 = unchanged). Pitch is preserved."}, "filename": _ANAME}, ["path"])
async def t_adjust_audio(ctx, a):
    try:
        p, info = await _open_audio(ctx, a["path"])
        vol, speed = max(-60.0, min(_num(a, "volume_db"), 30.0)), _num(a, "speed", 1.0)
        fi, fo, norm = max(0.0, _num(a, "fade_in_seconds")), max(0.0, _num(a, "fade_out_seconds")), bool(a.get("normalize"))
        if not 0.5 <= speed <= 2.0:
            return err("speed must be between 0.5 and 2.0.")
        if not (vol or norm or fi or fo or speed != 1.0):
            return err("Nothing to change: give volume_db, normalize, fade_in_seconds, fade_out_seconds or speed.")
        if fi + fo > info["duration"] / speed:
            return err(f"The fades are longer than the audio ({_adesc(info)}).")
        dest = _audio_dest(p, a.get("filename"), f"{p.stem}_adjusted")
        await media.adjust_audio(p, dest, info, volume_db=vol, normalize=norm, speed=speed, fade_in=fi, fade_out=fo)
        did = [f"speed x{speed:g}"] * (speed != 1.0) + ["normalized loudness"] * norm + [f"volume {vol:+g} dB"] * bool(vol) + [f"{fi:g}s fade in"] * bool(fi) + [f"{fo:g}s fade out"] * bool(fo)
        return await _edited([dest], f"Adjusted {p.name} ({_adesc(info)}): {', '.join(did)}.")
    except Exception as e:
        return err(f"Could not adjust the audio: {e}")


@tool("convert_audio",
      "Save audio in another format (mp3, wav, flac, ogg, m4a, opus). Also pulls the soundtrack out of a video: give the video as path.",
      {"path": _ASRC, "format": {"type": "string", "enum": [e[1:] for e in media.AUDIO_CODECS]}, "filename": {"type": "string"}}, ["path", "format"])
async def t_convert_audio(ctx, a):
    try:
        p, info = await _open_audio(ctx, a["path"])
        dest = _audio_dest(p, _stem(str(a.get("filename") or p.name)), p.stem, a.get("format"))
        await media.audio_graph([p], dest, "[0:a]anull[a]")
        return await _edited([dest], f"Saved the audio of {p.name} ({_adesc(info)}) as {dest.suffix[1:]}:")
    except Exception as e:
        return err(f"Could not convert the audio: {e}")


@tool("set_video_audio",
      "Put a soundtrack on a video, or remove its sound. Give audio to replace the video's sound with it (or, with mix true, to add it on top of the existing sound); "
      "omit audio to make the video silent. The picture is not re-encoded (unless its format cannot go into the new file, e.g. WebM or GIF to MP4). Audio longer than the video is cut off; shorter audio is followed by silence.",
      {"path": _SRC, "audio": {"type": "string", "description": "Audio file (or a video whose sound to use). Omit to remove the sound."},
       "mix": {"type": "boolean", "description": "Keep the video's existing sound and add the new audio on top (default false = replace)."},
       "volume_db": {"type": "number", "description": "Volume change for the new audio in decibels (default 0)."}, "filename": {"type": "string"}}, ["path"])
async def t_set_video_audio(ctx, a):
    try:
        p, info = await _open_video(ctx, a["path"])
        ap = None
        if (a.get("audio") or "").strip():
            ap, _ = await _open_audio(ctx, a["audio"])
        elif not info["audio"]:
            return err("That video already has no sound.")
        ext = p.suffix.lower() if p.suffix.lower() in (".mp4", ".mov", ".mkv") else ".mp4"
        dest = _edit_dest(a.get("filename") or f"{p.stem}_{'audio' if ap else 'silent'}", ext)
        mix = bool(a.get("mix"))
        await media.set_video_audio(p, dest, info, ap, mix=mix, volume_db=max(-60.0, min(_num(a, "volume_db"), 30.0)))
        head = "Removed the sound from" if not ap else f"Mixed {ap.name} into" if mix and info["audio"] else f"Set {ap.name} as the sound of"
        return await _edited([dest], f"{head} {p.name}:")
    except Exception as e:
        return err(f"Could not change the video's audio: {e}")


# ================================================================ web
@tool("fetch_url", "Fetch a web page or text resource and return readable text. Use offset to page through long pages.",
      {"url": {"type": "string"}, "offset": {"type": "integer"}, "max_chars": {"type": "integer"}}, ["url"])
async def t_fetch_url(ctx, a):
    try:
        async with public_session(headers={"User-Agent": UA}, timeout=aiohttp.ClientTimeout(total=60)) as s:
            async with public_get(s, a["url"]) as r:
                ctype = r.headers.get("Content-Type", "").lower()
                if r.status >= 400:
                    return err(f"HTTP {r.status}")
                binary = f"Binary content ({ctype}). Use view_image/view_video with this URL, or download_url to save it."
                if any(x in ctype for x in ("image/", "video/", "audio/", "font/", "model/", "octet-stream", "zip", "application/pdf")):
                    return ToolResult(binary)
                raw = bytearray()
                async for chunk in r.content.iter_chunked(1 << 16):   # read() alone returns only what has arrived so far
                    raw += chunk
                    if len(raw) >= 6_000_000:
                        break
                if b"\x00" in raw[:4096] and not raw.startswith((b"\xff\xfe", b"\xfe\xff")):   # mislabelled binary (UTF-16 text has a BOM)
                    return ToolResult(binary)
                charset = r.charset
                if not charset:   # no charset in the header: HTML names its own in a <meta> tag
                    m = re.search(rb"""<meta[^>]+charset\s*=\s*["']?\s*([\w.:-]+)""", bytes(raw[:4096]), re.I)
                    charset = m.group(1).decode("ascii", "replace") if m else "utf-8"
                try:
                    text = raw.decode(charset, "replace")
                except LookupError:   # unknown charset name
                    text = raw.decode("utf-8", "replace")
    except Exception as e:
        return err(f"Fetch failed: {_why(e)}")
    if "html" in ctype:
        text = html_to_text(text)
    off, lim = max(0, int(a.get("offset") or 0)), max(1, min(int(a.get("max_chars") or MAX_TEXT), 4 * MAX_TEXT))
    out = text[off: off + lim]
    if off + lim < len(text):
        out += f"\n… [{len(text) - off - lim} more chars; call again with offset={off + lim}]"
    return ToolResult(out)


@tool("download_url", "Download a file from a URL into ComfyUI's input folder so workflows (LoadImage etc.) can use it. Returns the input filename.",
      {"url": {"type": "string"}, "filename": {"type": "string"}}, ["url"])
async def t_download_url(ctx, a):
    if not _setting("allow_url_downloads", True):
        return err("Downloading content from URLs is disabled in Settings > Security.")
    try:
        data, ctype = await _download(a["url"])
    except Exception as e:
        return err(_why(e))
    name = a.get("filename") or Path(urllib.parse.urlparse(a["url"]).path).name or "download"
    if not Path(name).suffix:
        name += _guess_ext(data, ctype)
    att = await asyncio.to_thread(store.add_attachment, ctx.conv_id, name, data, ctype)
    comfy_name = att["comfy_name"]
    if not comfy_name:   # attachments are copied to input/ only for media; this tool promises the file is there for any loader node
        comfy_name = f"dummies_{att['id']}_{att['name']}"
        try:
            await asyncio.to_thread(shutil.copyfile, att["path"], ops.comfy_dirs()["input"] / comfy_name)
        except OSError as e:
            return err(f"Downloaded, but could not copy it into the input folder: {e}")
    return ToolResult(f"Saved. Use input filename '{comfy_name}' in LoadImage/LoadVideo nodes ({len(data)} bytes).")


_MAGIC = [(b"\x89PNG\r\n\x1a\n", ".png"), (b"\xff\xd8\xff", ".jpg"), (b"GIF8", ".gif"), (b"BM", ".bmp"), (b"ID3", ".mp3"), (b"fLaC", ".flac"),
          (b"OggS", ".ogg"), (b"\x1aE\xdf\xa3", ".webm"), (b"glTF", ".glb")]
_CTYPE_EXT = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp", "image/gif": ".gif", "image/bmp": ".bmp",
              "video/mp4": ".mp4", "video/webm": ".webm", "video/quicktime": ".mov", "video/x-matroska": ".mkv",
              "audio/mpeg": ".mp3", "audio/mp3": ".mp3", "audio/wav": ".wav", "audio/x-wav": ".wav", "audio/wave": ".wav", "audio/flac": ".flac",
              "audio/x-flac": ".flac", "audio/ogg": ".ogg", "audio/opus": ".opus", "audio/mp4": ".m4a", "audio/x-m4a": ".m4a", "audio/aac": ".m4a",
              "model/gltf-binary": ".glb"}


def _guess_ext(data: bytes, ctype: str) -> str:
    """A file extension for a download whose URL has none: from its Content-Type, else from its first bytes."""
    ct = ctype.split(";")[0].strip().lower()
    if ct in _CTYPE_EXT:
        return _CTYPE_EXT[ct]
    head = bytes(data[:16])
    if head[:4] == b"RIFF":
        return {b"WEBP": ".webp", b"WAVE": ".wav", b"AVI ": ".avi"}.get(head[8:12], "")
    if head[4:8] == b"ftyp":
        return ".m4a" if head[8:11] == b"M4A" else ".mov" if head[8:10] == b"qt" else ".mp4"
    for magic, ext in _MAGIC:
        if head.startswith(magic):
            return ext
    return ".jpg" if ct.startswith("image/") else ".mp4" if ct.startswith("video/") else ".mp3" if ct.startswith("audio/") else ""


def _hf_headers() -> dict[str, str]:
    tok = _setting("hf_token", "")
    return {"User-Agent": UA, **({"Authorization": f"Bearer {tok}"} if tok else {})}


@tool("huggingface_search",
      "Search the Hugging Face Hub for models (or datasets/spaces). Returns repo ids, downloads, likes, tags. "
      "Use huggingface_files to browse a repo, then huggingface_download to install a file.",
      {"query": {"type": "string"}, "kind": {"type": "string", "enum": ["models", "datasets", "spaces"]},
       "filter": {"type": "string", "description": "Optional tag/pipeline filter, e.g. 'text-to-image', 'gguf', 'lora'"},
       "limit": {"type": "integer"}}, ["query"])
async def t_hf_search(ctx, a):
    kind = a.get("kind") or "models"
    params = {"search": a["query"], "limit": str(min(int(a.get("limit") or 10), 30)), "sort": "downloads", "direction": "-1"}
    if a.get("filter"):
        params["filter"] = a["filter"]
    try:
        async with aiohttp.ClientSession(headers=_hf_headers(), timeout=aiohttp.ClientTimeout(total=30)) as s:
            async with s.get(f"https://huggingface.co/api/{kind}", params=params) as r:
                if r.status >= 400:
                    return err(f"Hugging Face HTTP {r.status}")
                data = await r.json()
    except Exception as e:
        return err(f"Hugging Face search failed: {_why(e)}")
    if not data:
        return ToolResult("No results.")
    lines = [f"{d.get('id')} | downloads {d.get('downloads', 0)} | likes {d.get('likes', 0)} | "
             f"{d.get('pipeline_tag') or ''} | {', '.join((d.get('tags') or [])[:6])}" for d in data]
    return ToolResult("\n".join(lines))


@tool("huggingface_files", "List the files in a Hugging Face repo (with sizes) so you can pick one to download.",
      {"repo_id": {"type": "string"}, "revision": {"type": "string"}, "kind": {"type": "string", "enum": ["models", "datasets", "spaces"]}},
      ["repo_id"])
async def t_hf_files(ctx, a):
    kind = a.get("kind") or "models"
    rev = a.get("revision") or "main"
    try:
        async with aiohttp.ClientSession(headers=_hf_headers(), timeout=aiohttp.ClientTimeout(total=30)) as s:
            async with s.get(f"https://huggingface.co/api/{kind}/{a['repo_id']}/tree/{rev}", params={"recursive": "true"}) as r:
                if r.status >= 400:
                    return err(f"Hugging Face HTTP {r.status} (private/gated repos need a token in Settings > Security)")
                data = await r.json()
    except Exception as e:
        return err(f"Failed: {_why(e)}")
    files = [d for d in data if d.get("type") == "file"]
    return ToolResult("\n".join(f"{d['path']} ({d.get('size', 0) / 1e6:.1f} MB)" for d in files[:300]) or "No files.")


@tool("huggingface_download",
      "Download a file from a Hugging Face repo into a ComfyUI models subfolder (e.g. checkpoints, loras, vae, diffusion_models, text_encoders). "
      "Runs in the background of this call and may take minutes for large files. Returns the saved model name to use in loader nodes.",
      {"repo_id": {"type": "string"}, "filename": {"type": "string", "description": "Path of the file inside the repo"},
       "folder": {"type": "string", "description": "ComfyUI models subfolder, e.g. loras"},
       "revision": {"type": "string"}, "save_as": {"type": "string"}}, ["repo_id", "filename", "folder"])
async def t_hf_download(ctx, a):
    if not _setting("allow_hf_downloads", True):
        return err("Downloading AI models from Hugging Face is disabled in Settings > Security.")
    folder = a["folder"].strip().strip("/")
    if not re.fullmatch(r"[A-Za-z0-9_\-]+(/[A-Za-z0-9_\-]+)*", folder):
        return err("Invalid folder name.")
    # the pattern above allows no '.' or '..', so this stays inside models/ by construction; it is not resolved because
    # model folders are often links to another drive
    dest_dir = ops.comfy_dirs()["root"] / "models" / folder
    name = Path(a.get("save_as") or a["filename"]).name
    if name in ("", ".", ".."):
        return err("Invalid file name.")
    dest = dest_dir / name
    if dest.exists():
        return ToolResult(f"Already installed: {folder}/{name}")
    rev = a.get("revision") or "main"
    url = f"https://huggingface.co/{a['repo_id']}/resolve/{rev}/{urllib.parse.quote(a['filename'])}"
    tmp = dest.with_suffix(dest.suffix + ".part")
    try:
        async with aiohttp.ClientSession(headers=_hf_headers(), timeout=aiohttp.ClientTimeout(total=None, sock_read=120)) as s:
            async with s.get(url, allow_redirects=True) as r:
                if r.status in (401, 403):
                    return err(f"HTTP {r.status}: gated/private repo. Add a Hugging Face token (and accept the model license) in Settings > Security.")
                if r.status >= 400:
                    return err(f"HTTP {r.status} for {url}")
                total = int(r.headers.get("Content-Length") or 0)
                done = last = 0
                dest_dir.mkdir(parents=True, exist_ok=True)   # only now: a wrong repo or file name must not leave an empty folder
                with open(tmp, "wb") as f:
                    async for chunk in r.content.iter_chunked(1 << 20):
                        f.write(chunk)
                        done += len(chunk)
                        if total and done - last > total // 20:
                            last = done
                            await ctx.progress({"stage": "running", "title": f"downloading {name}", "value": done // (1 << 20), "max": max(total // (1 << 20), 1)})
        tmp.replace(dest)
    except Exception as e:
        return err(f"Download failed: {_why(e)}")
    finally:
        tmp.unlink(missing_ok=True)   # also on Stop; after a successful rename there is nothing left to remove
    loader_name = "/".join(folder.split("/")[1:] + [name])   # loaders list files relative to the model type's folder
    return ToolResult(f"Saved {folder}/{name} ({dest.stat().st_size / 1e6:.1f} MB). Use '{loader_name}' in the matching loader node (refresh node definitions if it is not listed).")


@tool("add_memory",
      "Save a short durable note (a lesson learned, a user preference, a model/workflow tip) that will be shown to you in every future chat. "
      "Keep it to one concise, self-contained sentence or two. Don't save secrets or one-off details.",
      {"text": {"type": "string"}}, ["text"])
async def t_add_memory(ctx, a):
    from . import memories
    if not (a.get("text") or "").strip():
        return err("text is empty")
    try:
        m = memories.add(a["text"])
    except ValueError as e:
        return err(str(e))
    return ToolResult(f"Saved memory [{m['id']}].")


@tool("get_datetime_now", "Get the current local date, time, weekday and timezone of the server this assistant runs on.", {}, [])
async def t_get_datetime_now(ctx, a):
    import datetime as _dt
    now = _dt.datetime.now().astimezone()
    return ToolResult(f"{now.strftime('%Y-%m-%d %H:%M:%S')} ({now.strftime('%A')}), timezone {now.tzname()} (UTC{now.strftime('%z')}); ISO 8601: {now.isoformat(timespec='seconds')}")


@tool("list_conversations",
      "List your most recent past chats with the user (newest first): id, title, last activity and how many messages each has. "
      "Use the ids with search_conversations and get_messages to look back at earlier work.",
      {"limit": {"type": "integer", "description": "How many conversations to list (default 20, max 100)."}})
async def t_list_conversations(ctx, a):
    from . import history, memories
    rows = history.list_recent(min(100, max(1, int(a.get("limit") or 20))))
    if not rows:
        return ToolResult("No conversations yet.")
    lines = []
    for c in rows:
        flags = (" [pinned]" if c.get("pinned") else "") + (" [archived]" if c.get("archived") else "") + (" [this chat]" if c["id"] == ctx.conv_id else "")
        lines.append(f"{c['id']} | {c.get('title') or 'Untitled'} | last active {memories.fmt_time(c.get('updated'))} | {c['messages']} messages{flags}")
    return ToolResult("\n".join(lines))


@tool("search_conversations",
      "Fuzzy-search the text of past chats (user messages, your replies, tool calls and tool results), in one conversation or in all of them. Tolerates typos and word stems. "
      "Each hit shows the conversation, the message number it is in, who said it, and surrounding text; use get_messages with that number to read more around it.",
      {"query": {"type": "string", "description": "Words or a phrase to look for, matched approximately."},
       "conversation_id": {"type": "string", "description": "Limit the search to one conversation (id from list_conversations). Omit to search all."},
       "chars_before": {"type": "integer", "description": "Characters of context before each match (default 200)."},
       "chars_after": {"type": "integer", "description": "Characters of context after each match (default 200)."},
       "max_results": {"type": "integer", "description": "Max hits to return (default 10, max 30)."}}, ["query"])
async def t_search_conversations(ctx, a):
    from . import history, memories
    q = (a.get("query") or "").strip()
    if not q:
        return err("query is empty")
    cid = None
    if a.get("conversation_id"):
        cid = history.resolve_id(a["conversation_id"])
        if not cid:
            return err(f"No conversation with id '{a['conversation_id']}'. Use list_conversations.")
    clamp = lambda v, d: max(0, min(2000, int(v if v is not None else d)))
    before, after = clamp(a.get("chars_before"), 200), clamp(a.get("chars_after"), 200)
    hits = await asyncio.to_thread(history.search, q, cid, before, after, min(30, max(1, int(a.get("max_results") or 10))), ctx.conv_id)
    if not hits:
        return ToolResult("No matches." + ("" if cid else " (All conversations were searched.)"))
    out = []
    for h in hits:
        c = h["conv"]
        out.append(f"[{c['id']}] \"{c.get('title') or 'Untitled'}\" · message #{h['num']} ({h['role']}, {memories.fmt_time(h['created'])}) · match {h['score']:.2f}\n{h['snippet']}")
    return ToolResult("\n\n---\n\n".join(out))


@tool("get_messages",
      "Read a range of messages from a past (or the current) chat, by message number (1-based, as shown by search_conversations; list_conversations gives the totals). "
      "Walk a conversation by calling it repeatedly with consecutive ranges. Long messages are clipped; attachments are listed by name.",
      {"conversation_id": {"type": "string"},
       "message_num_start": {"type": "integer", "description": "First message number (default 1)."},
       "message_num_end": {"type": "integer", "description": "Last message number, inclusive (default start+9; at most 40 messages per call)."}}, ["conversation_id"])
async def t_get_messages(ctx, a):
    from . import history
    cid = history.resolve_id(a["conversation_id"])
    if not cid:
        return err(f"No conversation with id '{a['conversation_id']}'. Use list_conversations.")
    msgs = history.transcript(cid)
    total = len(msgs)
    if not total:
        return ToolResult("That conversation has no messages.")
    start = max(1, int(a.get("message_num_start") or 1))
    end = int(a.get("message_num_end") or start + 9)
    if end < start:
        return err(f"message_num_end ({end}) is before message_num_start ({start}). Message numbers run from 1 to {total}.")
    end = min(total, end, start + 39)
    if start > total:
        return err(f"Start {start} is past the end: that conversation has {total} messages.")
    sel = [m for m in msgs if start <= m["num"] <= end]
    per = max(800, 24000 // max(1, len(sel)))
    head = f"Conversation {cid} \"{(store.get_conversation(cid) or {}).get('title', '')}\": messages {start}-{end} of {total}."
    tail = f"\n\n(Next: message_num_start={end + 1})" if end < total else "\n\n(End of conversation.)"
    return ToolResult(head + "\n\n" + "\n\n".join(history.fmt_message(m, per) for m in sel) + tail)


@tool("list_memories",
      "List saved memories (id and text), newest last. Use limit=-1 (default) for all of them, or a positive number for only the most recent N.",
      {"limit": {"type": "integer", "description": "-1 for all (default), or the number of most recent memories to return."}}, [])
async def t_list_memories(ctx, a):
    from . import memories
    items = memories.list_memories()
    lim = a.get("limit", -1)
    lim = -1 if lim is None else int(lim)
    if not items:
        return ToolResult("No memories.")
    if lim == 0:
        return ToolResult(f"{len(items)} memories are saved; limit=0 lists none of them. Use limit=-1 for all.")
    if lim > 0:
        items = items[-lim:]
    return ToolResult("\n".join(memories.line(m) for m in items))


@tool("get_memory", "Read the current (latest) text of one memory by its id.",
      {"id": {"type": "string"}}, ["id"])
async def t_get_memory(ctx, a):
    from . import memories
    m = memories.get(a.get("id") or "")
    if not m:
        return err(f"No memory with id '{a.get('id')}'.")
    return ToolResult(memories.line(m))


@tool("search_memories",
      "Fuzzy-search saved memories. Matches approximately (typos, word stems, partial phrases) and returns the best matches with a 0-1 score.",
      {"approximate_string_match": {"type": "string", "description": "Text to look for, matched approximately."},
       "limit": {"type": "integer", "description": "Max results (default 10)."}}, ["approximate_string_match"])
async def t_search_memories(ctx, a):
    from . import memories
    q = (a.get("approximate_string_match") or "").strip()
    if not q:
        return err("approximate_string_match is empty")
    res = memories.search(q, int(a.get("limit") or 10))
    if not res:
        return ToolResult("No matching memories.")
    return ToolResult("\n".join(f"({s:.2f}) " + memories.line(m) for s, m in res))


@tool("edit_memory", "Replace the text of an existing memory by its id (shown in brackets in your memories list).",
      {"id": {"type": "string"}, "text": {"type": "string"}}, ["id", "text"])
async def t_edit_memory(ctx, a):
    from . import memories
    if not (a.get("text") or "").strip():
        return err("text is empty. Use remove_memory to delete a memory.")
    try:
        ok = memories.edit(a["id"], a["text"])
    except ValueError as e:
        return err(str(e))
    return ToolResult(f"Updated [{a['id']}].") if ok else err(f"No memory with id '{a['id']}'.")


@tool("remove_memory", "Delete a memory by its id when it is wrong, outdated or no longer useful.",
      {"id": {"type": "string"}}, ["id"])
async def t_remove_memory(ctx, a):
    from . import memories
    return ToolResult(f"Removed [{a['id']}].") if memories.remove(a["id"]) else err(f"No memory with id '{a['id']}'.")


@tool("web_image_search",
      "Search the web for images (DuckDuckGo). Returns, per image: description, image URL, source page URL and size. "
      "Pass the returned `next` value back as `next` to get the following group of results. "
      "Use view_image or download_url on an image URL to look at it or use it as an input.",
      {"query": {"type": "string"},
       "results": {"type": "integer", "description": "How many images to return (default 5, max 30)."},
       "next": {"type": "integer", "description": "Pagination offset: 0 for the first group (default), or the `next` value from the previous call."}},
      ["query"])
async def t_web_image_search(ctx, a):
    from . import websearch
    if not _setting("allow_web_search", True):
        return err("Web search is disabled in Settings > Security.")
    try:
        items, nxt, prov = await websearch.image_search(a["query"], a.get("results") or 5, a.get("next") or 0)
    except websearch.SearchError as e:
        return err(str(e))
    if not items:
        return ToolResult("No images found." if not a.get("next") else "No more images.")
    start = int(a.get("next") or 0)
    lines = []
    for i, x in enumerate(items, start + 1):
        size = f" ({x['width']}x{x['height']})" if x.get("width") else ""
        lines.append(f"{i}. {x['title'] or '(no description)'}{size}\n   image: {x['image']}\n   page: {x['page']}")
    foot = f"\n\nnext={nxt} for more results." if nxt is not None else "\n\nNo more results."
    return ToolResult("\n".join(lines) + foot + f"\n(source: {prov})")


@tool("web_reverse_image_search",
      "Reverse image search with TinEye: find where an image appears online and its other sizes/sources. "
      "`type` is 'URL' when `content` is an image URL, or 'StringEncodedImage' when `content` is the base64 (or data: URL) image itself. "
      "Pass `page` from the returned `next_page` to get more matches.",
      {"content": {"type": "string", "description": "Image URL, or base64-encoded image data."},
       "type": {"type": "string", "enum": ["URL", "StringEncodedImage"]},
       "page": {"type": "integer", "description": "Result page, starting at 1."}},
      ["content", "type"])
async def t_web_reverse_image_search(ctx, a):
    from . import websearch
    if not _setting("allow_web_search", True):
        return err("Web search is disabled in Settings > Security.")
    kind = str(a.get("type") or "URL")
    if kind.lower() not in ("url", "stringencodedimage"):
        return err("type must be 'URL' or 'StringEncodedImage'.")
    try:
        matches, nxt = await websearch.reverse_image_search(a["content"], kind, int(a.get("page") or 1))
    except websearch.SearchError as e:
        return err(str(e))
    except Exception as e:
        return err(f"Reverse image search failed: {_why(e)}")
    if not matches:
        return ToolResult("No matches found.")
    lines = [f"{i}. {m['domain']} - {m['page']}\n   image: {m['image']}" + (f"\n   crawled: {m['crawled']}" if m.get("crawled") else "")
             for i, m in enumerate(matches[:30], 1)]
    return ToolResult("\n".join(lines) + (f"\n\nnext_page={nxt}" if nxt else "\n\nNo more pages."))


@tool("web_search", "Search the web with DuckDuckGo. Returns titles, URLs and snippets; follow up with fetch_url.",
      {"query": {"type": "string"}, "max_results": {"type": "integer"}}, ["query"])
async def t_web_search(ctx, a):
    if not _setting("allow_web_search", True):
        return err("Web search is disabled in Settings > Security.")
    try:
        async with aiohttp.ClientSession(headers={"User-Agent": UA}, timeout=aiohttp.ClientTimeout(total=30)) as s:
            async with s.post("https://html.duckduckgo.com/html/", data={"q": a["query"]}) as r:
                if r.status != 200:   # 202 is DuckDuckGo's bot challenge page
                    return err(f"Search failed: DuckDuckGo answered HTTP {r.status}" + (" (it is rate-limiting this server; try again shortly)." if r.status in (202, 403, 429) else "."))
                html = await r.text()
    except Exception as e:
        return err(f"Search failed: {_why(e)}")
    import html as _h

    results = []
    links = list(re.finditer(r'<a[^>]*class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', html, re.S))
    for i, m in enumerate(links):
        between = html[m.end(): links[i + 1].start() if i + 1 < len(links) else len(html)]   # the snippet sits between two titles
        sm = re.search(r'class="result__snippet"[^>]*>(.*?)</a>', between, re.S)
        href, title, snip = _h.unescape(m.group(1)), re.sub(r"<[^>]+>", "", m.group(2)), re.sub(r"<[^>]+>", "", sm.group(1) if sm else "")
        q = urllib.parse.parse_qs(urllib.parse.urlparse(href).query)
        if "uddg" in q:
            href = q["uddg"][0]
        results.append(f"{_h.unescape(title).strip()}\n  {href}\n  {_h.unescape(snip).strip()}")
        if len(results) >= int(a.get("max_results") or 8):
            break
    return ToolResult("\n\n".join(results) or "No results (DuckDuckGo may be rate-limiting; try again shortly).")
