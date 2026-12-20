"""Live end-to-end driver: python tests/e2e.py <comfy_base> "<prompt>" [attachment ...]
Configures a b-line endpoint if none exists, sends a message, and prints the event stream."""
import json, sys, time, urllib.request, mimetypes, uuid

BASE = sys.argv[1].rstrip("/"); PROMPT = sys.argv[2]; FILES = sys.argv[3:]
import os
LLM = os.environ.get("E2E_LLM_BASE_URL", "http://localhost:8000/v1")  # OpenAI-compatible endpoint used if none is configured

def call(method, path, body=None, raw=None, headers=None):
    req = urllib.request.Request(BASE + "/simple/api" + path, method=method,
        data=raw if raw is not None else (json.dumps(body).encode() if body is not None else None),
        headers=headers or ({"Content-Type": "application/json"} if body is not None else {}))
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read() or b"{}")

s = call("GET", "/settings")
if not s["endpoints"]:
    s["endpoints"] = [{"id": "bline", "name": "b-line", "api_format": "openai_chat", "base_url": LLM, "api_key": "",
                       "model": "Qwen4-35B-A3B", "reasoning_effort": "low", "supports_images": True, "supports_video": True}]
    s["active_endpoint"] = "bline"; call("PUT", "/settings", s)
conv = call("POST", "/conversations", {})
atts = []
for f in FILES:
    b = uuid.uuid4().hex; data = open(f, "rb").read(); name = f.split("/")[-1]
    body = (f"--{b}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{name}\"\r\nContent-Type: {mimetypes.guess_type(name)[0] or 'application/octet-stream'}\r\n\r\n").encode() + data + f"\r\n--{b}--\r\n".encode()
    atts += [a["id"] for a in call("POST", "/uploads", raw=body, headers={"Content-Type": f"multipart/form-data; boundary={b}"})]
call("POST", f"/conversations/{conv['id']}/messages", {"text": PROMPT, "attachments": atts})
print("conversation", conv["id"])
with urllib.request.urlopen(BASE + f"/simple/api/conversations/{conv['id']}/stream?from=0", timeout=3600) as r:
    text = ""
    for line in r:
        if not line.startswith(b"data:"): continue
        ev = json.loads(line[5:])
        t = ev["type"]
        if t == "text": text += ev["delta"]
        elif t == "reasoning": pass
        elif t == "assistant_end":
            if text: print("ASSISTANT:", text); text = ""
        elif t == "tool_call": print("TOOL_CALL:", ev["name"], json.dumps(ev["args"])[:300])
        elif t == "tool_progress": pass
        elif t == "tool_result": print("TOOL_RESULT:", ("ERR " if ev["is_error"] else "") + ev["text"][:500].replace("\n", " | "), "display:", [d["name"] for d in ev["display"]])
        elif t == "error": print("ERROR:", ev["message"])
        elif t == "done": break
