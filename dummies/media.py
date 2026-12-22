"""Image/video helpers: LLM-ready encoding, ffprobe metadata, frame sampling."""
from __future__ import annotations

import asyncio
import base64
import io
import json
import mimetypes
import shutil
import tempfile
from pathlib import Path
from typing import Any

MAX_IMAGE_EDGE = 1280          # default long edge sent to the model
MAX_IMAGE_EDGE_LIMIT = 4096    # most the model may request
NATIVE_VIDEO_MAX_BYTES = 24 * 1024 * 1024


def parse_crop(crop: Any) -> list[float] | None:
    """[x0, y0, x1, y1] as fractions (0-1) of the image; values above 1 are treated as pixels by image_to_b64."""
    if not crop:
        return None
    if isinstance(crop, dict):
        crop = [crop.get("x0", crop.get("left", 0)), crop.get("y0", crop.get("top", 0)), crop.get("x1", crop.get("right", 1)), crop.get("y1", crop.get("bottom", 1))]
    try:
        v = [float(x) for x in crop]
    except (TypeError, ValueError):
        raise ValueError("crop must be [x0, y0, x1, y1]") from None
    if len(v) != 4:
        raise ValueError("crop must be [x0, y0, x1, y1]")
    return v


def clamp_edge(n: Any, default: int = MAX_IMAGE_EDGE) -> int:
    try:
        n = int(n)
    except (TypeError, ValueError):
        return default
    return max(64, min(n, MAX_IMAGE_EDGE_LIMIT))


def clamp_quality(q: Any, default: int = 88) -> int:
    try:
        q = int(q)
    except (TypeError, ValueError):
        return default
    return max(1, min(q, 100))


def image_to_b64(path: str | Path, max_edge: int = MAX_IMAGE_EDGE, quality: int = 88, crop: Any = None) -> tuple[str, str]:
    """Return (mime, base64) for an image: optionally cropped, downscaled to `max_edge` on its long side, re-encoded for the LLM."""
    return image_to_b64_info(path, max_edge, quality, crop)[:2]


def image_to_b64_info(path: str | Path, max_edge: int = MAX_IMAGE_EDGE, quality: int = 88, crop: Any = None) -> tuple[str, str, tuple[int, int], tuple[int, int]]:
    """Like image_to_b64 but also returns (original_size, sent_size)."""
    from PIL import Image  # ComfyUI already depends on Pillow

    max_edge, quality, box = clamp_edge(max_edge), clamp_quality(quality), parse_crop(crop)
    with Image.open(path) as im:
        im.seek(0)
        im = im.convert("RGBA" if im.mode in ("RGBA", "LA", "P") and "transparency" in im.info or im.mode == "RGBA" else "RGB")
        orig = im.size
        if box:
            w, h = im.size
            x0, y0, x1, y1 = box
            if max(box) <= 1.0:
                x0, x1, y0, y1 = x0 * w, x1 * w, y0 * h, y1 * h
            x0, x1 = sorted((max(0, min(w, x0)), max(0, min(w, x1))))
            y0, y1 = sorted((max(0, min(h, y0)), max(0, min(h, y1))))
            if x1 - x0 < 8 or y1 - y0 < 8:
                raise ValueError("crop region is empty or too small")
            im = im.crop((round(x0), round(y0), round(x1), round(y1)))
        if max(im.size) > max_edge:
            im.thumbnail((max_edge, max_edge), Image.LANCZOS)
        buf = io.BytesIO()
        if im.mode == "RGBA":
            im.save(buf, "PNG")
            mime = "image/png"
        else:
            im.save(buf, "JPEG", quality=quality)
            mime = "image/jpeg"
        sent = im.size
    return mime, base64.b64encode(buf.getvalue()).decode(), orig, sent


async def _run(*cmd: str, timeout: float = 120) -> tuple[int, bytes, bytes]:
    proc = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        raise
    return proc.returncode or 0, out, err


async def probe(path: str | Path) -> dict[str, Any]:
    """ffprobe metadata summary (duration, resolution, fps, codecs)."""
    if not shutil.which("ffprobe"):
        return {}
    code, out, _ = await _run(
        "ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)
    )
    if code:
        return {}
    j = json.loads(out or b"{}")
    info: dict[str, Any] = {}
    fmt = j.get("format", {})
    if fmt.get("duration"):
        info["duration_s"] = round(float(fmt["duration"]), 2)
    if fmt.get("size"):
        info["size_bytes"] = int(fmt["size"])
    for s in j.get("streams", []):
        if s.get("codec_type") == "video" and "video" not in info:
            fr = s.get("avg_frame_rate", "0/1")
            try:
                n, d = fr.split("/")
                fps = round(float(n) / float(d), 2) if float(d) else 0
            except Exception:
                fps = 0
            info["video"] = {
                "codec": s.get("codec_name"), "width": s.get("width"), "height": s.get("height"), "fps": fps,
            }
        elif s.get("codec_type") == "audio" and "audio" not in info:
            info["audio"] = {"codec": s.get("codec_name"), "channels": s.get("channels")}
    return info


async def sample_frames(
    path: str | Path,
    *,
    max_frames: int = 8,
    at: list[float] | None = None,
    max_edge: int = 768,
    quality: int = 85,
    crop: Any = None,
) -> list[tuple[str, str, float]]:
    """Evenly spaced (or explicit-timestamp) frames as (mime, base64, t_seconds)."""
    if not shutil.which("ffmpeg"):
        raise RuntimeError("ffmpeg is not installed on the ComfyUI host")
    meta = await probe(path)
    dur = float(meta.get("duration_s") or 0)
    if at:
        times = [max(0.0, min(t, max(dur - 0.05, 0))) for t in at]
    elif dur <= 0:
        times = [0.0]
    else:
        n = max(1, min(max_frames, 32))
        times = [dur * (i + 0.5) / n for i in range(n)]
    max_edge, qv = clamp_edge(max_edge, 768), max(2, min(31, round(31 - clamp_quality(quality, 85) * 0.29)))
    box = parse_crop(crop)
    filters = []
    if box:
        x0, y0, x1, y1 = box
        if max(box) <= 1.0:
            filters.append(f"crop=iw*{max(x1 - x0, 0.01):.4f}:ih*{max(y1 - y0, 0.01):.4f}:iw*{x0:.4f}:ih*{y0:.4f}")
        else:
            filters.append(f"crop={max(int(x1 - x0), 8)}:{max(int(y1 - y0), 8)}:{int(x0)}:{int(y0)}")
    filters.append(f"scale='if(gt(iw,ih),min({max_edge},iw),-2)':'if(gt(iw,ih),-2,min({max_edge},ih))'")
    vf = ",".join(filters)
    frames = []
    with tempfile.TemporaryDirectory(prefix="dummies_frames_") as tmp:
        for i, t in enumerate(times):
            out = Path(tmp) / f"f{i}.jpg"
            code, _, _ = await _run(
                "ffmpeg", "-y", "-v", "error", "-ss", f"{t:.3f}", "-i", str(path), "-frames:v", "1",
                "-vf", vf, "-q:v", str(qv), str(out),
            )
            if code == 0 and out.exists():
                frames.append(("image/jpeg", base64.b64encode(out.read_bytes()).decode(), t))
    return frames


async def video_for_native(path: str | Path) -> tuple[str, str]:
    """Base64 mp4 for native video input; downscale/transcode when the file is large."""
    p = Path(path)
    if p.stat().st_size <= NATIVE_VIDEO_MAX_BYTES and p.suffix.lower() in (".mp4", ".webm", ".mov"):
        mime = mimetypes.guess_type(p.name)[0] or "video/mp4"
        return mime, await asyncio.to_thread(lambda: base64.b64encode(p.read_bytes()).decode())
    if not shutil.which("ffmpeg"):
        raise RuntimeError("video too large for native input and ffmpeg is unavailable")
    with tempfile.TemporaryDirectory(prefix="dummies_vid_") as tmp:
        out = Path(tmp) / "small.mp4"
        code, _, err = await _run(
            "ffmpeg", "-y", "-v", "error", "-i", str(p), "-vf", "scale='min(854,iw)':-2", "-r", "12",
            "-c:v", "libx264", "-crf", "30", "-preset", "veryfast", "-an", "-movflags", "+faststart", str(out),
            timeout=600,
        )
        if code or not out.exists():
            raise RuntimeError(f"ffmpeg transcode failed: {err.decode(errors='ignore')[-300:]}")
        return "video/mp4", base64.b64encode(out.read_bytes()).decode()
