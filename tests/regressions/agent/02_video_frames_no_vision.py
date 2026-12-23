"""An endpoint marked 'Model can see images: off' must never be sent image parts; an attached video is sent as image frames anyway."""
import asyncio, sys; sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
from _prelude import *
from dummies import agent, store, media, llm

async def fake_frames(path, max_frames=8, **k):       # stands in for ffmpeg frame extraction
    return [("image/jpeg", "QUJD", 0.5), ("image/jpeg", "QUJD", 1.5)]
media.sample_frames = fake_frames
EP = {"id": "e", "api_format": "openai_chat", "base_url": "http://x", "model": "text-only", "supports_images": False, "supports_video": False}

async def main():
    cid = store.create_conversation()["id"]
    img = store.add_attachment(cid, "pic.png", b"\x89PNG not really")
    vid = store.add_attachment(cid, "clip.mp4", b"\x00\x00\x00 ftypisom")
    atts = [{k: a[k] for k in ("id", "name", "kind", "mime", "path", "comfy_name")} for a in (img, vid)]
    store.add_message(cid, "user", {"text": "upscale this video", "attachments": atts})
    msgs = await agent.prepare(store.get_messages(cid), EP, cid)
    parts = msgs[-1]["parts"]
    print("user parts:", [(p["type"], p.get("text", "")[:60]) for p in parts])
    payload = llm._chat_messages(msgs)[-1]["content"]
    kinds = [p["type"] for p in payload] if isinstance(payload, list) else ["text"]
    print("chat payload content types:", kinds)
    check("image attachment is omitted for a no-vision model (control)", any("omitted: model has no vision" in p.get("text", "") for p in parts))
    check("no image parts are built from a video for a no-vision model", not any(p["type"] == "image" for p in parts))
    check("request payload to the text-only model carries no image_url", "image_url" not in kinds)
asyncio.run(main()); finish()
