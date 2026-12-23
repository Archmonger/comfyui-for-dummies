"""Image/video helpers: LLM-ready encoding, ffprobe metadata, frame sampling."""
from __future__ import annotations

import asyncio
import base64
import contextlib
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


def crop_box(box: list[float], w: int, h: int) -> tuple[int, int, int, int]:
    """A crop [x0, y0, x1, y1] (fractions 0-1, or pixels when any value is above 1) as a pixel box inside a w x h picture."""
    x0, y0, x1, y1 = box
    if max(box) <= 1.0:
        x0, x1, y0, y1 = x0 * w, x1 * w, y0 * h, y1 * h
    x0, x1 = sorted((max(0, min(w, x0)), max(0, min(w, x1))))
    y0, y1 = sorted((max(0, min(h, y0)), max(0, min(h, y1))))
    if x1 - x0 < 8 or y1 - y0 < 8:
        raise ValueError("crop region is empty or too small")
    return round(x0), round(y0), round(x1), round(y1)


def load_image(im):
    """An opened PIL image as upright 8-bit RGB (RGBA when it has transparency): first frame, camera rotation baked in,
    16-bit / float greyscale (depth maps) scaled to 0-255 instead of clipped."""
    from PIL import ImageOps

    im.seek(0)
    im = ImageOps.exif_transpose(im)
    if im.mode in ("I", "F") or im.mode.startswith("I;16"):
        if im.mode.startswith("I;16"):
            im = im.convert("I")
        hi = im.getextrema()[1]
        scale = 255 / 65535 if 255 < hi <= 65535 else 255 / hi if hi > 65535 else 255.0 if im.mode == "F" and 0 < hi <= 1 else 1.0
        im = im.point(lambda v: v * scale).convert("L")
    alpha = im.mode in ("RGBA", "LA", "PA") or "transparency" in im.info
    return im.convert("RGBA" if alpha else "RGB")


def image_to_b64(path: str | Path, max_edge: int = MAX_IMAGE_EDGE, quality: int = 88, crop: Any = None) -> tuple[str, str]:
    """Return (mime, base64) for an image: optionally cropped, downscaled to `max_edge` on its long side, re-encoded for the LLM."""
    return image_to_b64_info(path, max_edge, quality, crop)[:2]


def image_to_b64_info(path: str | Path, max_edge: int = MAX_IMAGE_EDGE, quality: int = 88, crop: Any = None) -> tuple[str, str, tuple[int, int], tuple[int, int]]:
    """Like image_to_b64 but also returns (original_size, sent_size)."""
    from PIL import Image  # ComfyUI already depends on Pillow

    max_edge, quality, box = clamp_edge(max_edge), clamp_quality(quality), parse_crop(crop)
    with Image.open(path) as src:
        im = load_image(src)
        orig = im.size
        if box:
            im = im.crop(crop_box(box, *im.size))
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
    except BaseException:   # timeout or Stop: do not leave ffmpeg running
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        await asyncio.shield(proc.wait())
        raise
    return proc.returncode or 0, out, err


def _rotated(s: dict[str, Any]) -> bool:
    """Whether a video stream is stored sideways (a phone held upright): players and ffmpeg show it turned by 90 degrees."""
    rot = (s.get("tags") or {}).get("rotate")
    for sd in s.get("side_data_list") or []:
        if sd.get("rotation") is not None:
            rot = sd["rotation"]
    try:
        return round(abs(float(rot or 0))) % 180 == 90
    except (TypeError, ValueError):
        return False


def _display_size(s: dict[str, Any]) -> tuple[Any, Any]:
    w, h = s.get("width"), s.get("height")
    return (h, w) if _rotated(s) else (w, h)


async def probe(path: str | Path) -> dict[str, Any]:
    """ffprobe metadata summary (duration, resolution, fps, codecs)."""
    return (await _probe(path))[0]


async def _probe(path: str | Path) -> tuple[dict[str, Any], float]:
    """(probe summary, duration of the video stream itself or 0)."""
    if not shutil.which("ffprobe"):
        return {}, 0.0
    code, out, _ = await _run(
        "ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)
    )
    if code:
        return {}, 0.0
    j = json.loads(out or b"{}")
    info: dict[str, Any] = {}
    vdur = 0.0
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
            w, h = _display_size(s)
            info["video"] = {"codec": s.get("codec_name"), "width": w, "height": h, "fps": fps}
            try:
                vdur = float(s.get("duration") or 0)
            except (TypeError, ValueError):
                vdur = 0.0
        elif s.get("codec_type") == "audio" and "audio" not in info:
            info["audio"] = {"codec": s.get("codec_name"), "channels": s.get("channels")}
    return info, vdur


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
    meta, vdur = await _probe(path)
    dur = vdur or float(meta.get("duration_s") or 0)
    video = meta.get("video") or {}
    # the last frame starts one frame before the end: seeking past it finds nothing
    last = max(dur - 1.5 / (video.get("fps") or 20), 0.0)
    if at:
        times = [max(0.0, min(float(t), last)) for t in at[:32]]
    elif dur <= 0:
        times = [0.0]
    else:
        n = max(1, min(max_frames, 32))
        times = [min(dur * (i + 0.5) / n, last) for i in range(n)]
    max_edge, qv = clamp_edge(max_edge, 768), max(2, min(31, round(31 - clamp_quality(quality, 85) * 0.29)))
    box = parse_crop(crop)
    filters = []
    if box and video.get("width") and video.get("height"):
        x0, y0, x1, y1 = crop_box(box, video["width"], video["height"])
        filters.append(f"crop={x1 - x0}:{y1 - y0}:{x0}:{y0}")
    elif box:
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
            "ffmpeg", "-y", "-v", "error", "-i", str(p), "-vf", "scale='trunc(min(854,iw)/2)*2':-2", "-r", "12",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "30", "-preset", "veryfast", "-an", "-movflags", "+faststart", str(out),
            timeout=600,
        )
        if code or not out.exists():
            raise RuntimeError(f"ffmpeg transcode failed: {err.decode(errors='ignore')[-300:]}")
        return "video/mp4", base64.b64encode(out.read_bytes()).decode()


# ---------------------------------------------------------------- basic editing (frame-accurate, re-encoded)
_ENC = ("-c:v", "libx264", "-preset", "medium", "-crf", "16", "-pix_fmt", "yuv420p", "-movflags", "+faststart")


async def video_info(path: str | Path) -> dict[str, Any]:
    """Exact frame count, fps, displayed size, codec and whether there is audio. Frames are counted from the packets that are
    actually shown (an MP4 cut with stream copy also carries lead-in packets that no player displays). "times" holds each
    frame's start time when the frame rate is uneven, else None."""
    if not shutil.which("ffprobe") or not shutil.which("ffmpeg"):
        raise RuntimeError("ffmpeg/ffprobe are not installed on the ComfyUI host")
    code, out, err = await _run(
        "ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
        "packet=pts_time,flags:stream=codec_name,avg_frame_rate,r_frame_rate,width,height:stream_side_data=rotation:stream_tags=rotate",
        "-print_format", "json", str(path))
    probed = json.loads(out or b"{}")
    streams = probed.get("streams") or []
    if code or not streams:
        raise RuntimeError(f"not a readable video: {err.decode(errors='ignore')[-200:]}")
    s = streams[0]
    shown = [p for p in probed.get("packets") or [] if "D" not in (p.get("flags") or "")]   # D = discarded, never displayed
    fps = 0.0
    for key in ("avg_frame_rate", "r_frame_rate"):
        try:
            n, d = s.get(key, "0/1").split("/")
            fps = float(n) / float(d)
        except Exception:
            fps = 0.0
        if fps > 0:
            break
    if fps <= 0:
        raise RuntimeError("could not determine the frame rate")
    _, aout, _ = await _run("ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=codec_name", "-of", "csv=p=0", str(path))
    w, h = _display_size(s)
    return {"frames": len(shown), "fps": fps, "width": w, "height": h, "audio": bool(aout.strip()),
            "codec": s.get("codec_name") or "", "times": _uneven_times(shown, fps)}


def _uneven_times(packets: list[dict[str, Any]], fps: float) -> list[float] | None:
    """Start time of every frame, counted from the first one, for variable-frame-rate video; None when frames are evenly spaced."""
    try:
        pts = sorted(float(p["pts_time"]) for p in packets)
    except (KeyError, TypeError, ValueError):
        return None
    if len(pts) < 2:
        return None
    times = [t - pts[0] for t in pts]
    return times if any(abs(t - i / fps) > 1.0 / fps for i, t in enumerate(times)) else None


def frame_time(info: dict[str, Any], n: int) -> float:
    """When frame n starts, in seconds from the first frame."""
    times = info.get("times")
    if not times:
        return n / info["fps"]
    return times[n] if n < len(times) else times[-1] + (n - len(times) + 1) / info["fps"]


def frame_at(info: dict[str, Any], seconds: float) -> int:
    """The frame nearest to a time in seconds."""
    times = info.get("times")
    if not times:
        return round(seconds * info["fps"])
    if seconds >= times[-1]:
        return len(times) - 1 + round((seconds - times[-1]) * info["fps"])
    import bisect

    i = bisect.bisect_left(times, seconds)
    return i - 1 if i and seconds - times[i - 1] < times[i] - seconds else i


async def _ffmpeg(*args: str, timeout: float = 1800) -> None:
    """Run ffmpeg; the last argument is the file it writes. A failed or stopped run leaves no partial file behind."""
    try:
        code, _, err = await _run("ffmpeg", "-y", "-v", "error", *args, timeout=timeout)
    except BaseException:
        Path(args[-1]).unlink(missing_ok=True)
        raise
    if code:
        Path(args[-1]).unlink(missing_ok=True)
        raise RuntimeError(f"ffmpeg failed: {err.decode(errors='ignore')[-400:]}")


async def cut_video(src: str | Path, dest: str | Path, start: int, end: int, info: dict[str, Any]) -> None:
    """Write frames [start, end) of `src` to `dest`, keeping the matching audio."""
    fc = f"[0:v]trim=start_frame={start}:end_frame={end},setpts=PTS-STARTPTS,scale=trunc(iw/2)*2:trunc(ih/2)*2[v]"   # the encoder needs even sides
    maps = ["-map", "[v]"]
    if info["audio"]:
        # apad: sound that ends before the picture is continued as silence instead of leaving the part without any
        # (padded to a fixed length: an endless apad before atrim never finishes for some inputs, e.g. Opus in WebM)
        t0, t1 = frame_time(info, start), frame_time(info, end)
        fc += f";[0:a]apad=whole_dur={t1:.6f},atrim=start={t0:.6f}:end={t1:.6f},asetpts=PTS-STARTPTS[a]"
        maps += ["-map", "[a]", "-c:a", "aac", "-b:a", "192k"]
    await _ffmpeg("-i", str(src), "-filter_complex", fc, *maps, *_ENC, str(dest))


async def concat_videos(srcs: list[Path], dest: str | Path, infos: list[dict[str, Any]]) -> bool:
    """Join videos end to end at the first one's size and frame rate. Returns whether audio was kept (only if every clip has it)."""
    w, h, fps = infos[0]["width"], infos[0]["height"], infos[0]["fps"]
    w, h = w - w % 2, h - h % 2
    audio = all(i["audio"] for i in infos)
    args: list[str] = []
    fc = ""
    for i, s in enumerate(srcs):
        args += ["-i", str(s)]
        fc += (f"[{i}:v]scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,"
               f"setsar=1,fps={fps:.6f},format=yuv420p[v{i}];")
    fc += "".join(f"[v{i}]" + (f"[{i}:a]" if audio else "") for i in range(len(srcs)))
    fc += f"concat=n={len(srcs)}:v=1:a={1 if audio else 0}[v]" + ("[a]" if audio else "")
    maps = ["-map", "[v]"] + (["-map", "[a]", "-c:a", "aac", "-b:a", "192k"] if audio else [])
    await _ffmpeg(*args, "-filter_complex", fc, *maps, *_ENC, str(dest))
    return audio


async def extract_frame(src: str | Path, dest: str | Path, frame: int) -> None:
    """Save one exact frame (0-based) as a lossless image."""
    await _ffmpeg("-i", str(src), "-vf", f"select=eq(n\\,{frame})", "-frames:v", "1", "-update", "1", str(dest), timeout=600)


# ---------------------------------------------------------------- audio editing
AUDIO_CODECS: dict[str, list[str]] = {
    ".wav": ["-c:a", "pcm_s16le"], ".flac": ["-c:a", "flac"], ".mp3": ["-c:a", "libmp3lame", "-q:a", "2"],
    ".ogg": ["-c:a", "libvorbis", "-q:a", "6"], ".m4a": ["-c:a", "aac", "-b:a", "192k"], ".opus": ["-c:a", "libopus", "-b:a", "128k"],
}


async def audio_info(path: str | Path) -> dict[str, Any]:
    """Duration, sample rate and channel count of the first audio stream (works on videos with sound too)."""
    if not shutil.which("ffprobe") or not shutil.which("ffmpeg"):
        raise RuntimeError("ffmpeg/ffprobe are not installed on the ComfyUI host")
    code, out, err = await _run(
        "ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
        "stream=codec_name,sample_rate,channels,duration:format=duration", "-print_format", "json", str(path))
    d = json.loads(out or b"{}")
    streams = d.get("streams") or []
    if code or not streams:
        raise RuntimeError("no audio found in that file" + (f": {err.decode(errors='ignore')[-200:]}" if err.strip() else ""))
    s = streams[0]
    dur = 0.0
    for v in (s.get("duration"), (d.get("format") or {}).get("duration")):
        try:
            dur = float(v)
        except (TypeError, ValueError):
            dur = 0.0
        if dur > 0:
            break
    if dur <= 0:   # streamed recordings (browser MediaRecorder WebM) carry no duration: read it off the last packet
        _, pout, _ = await _run("ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "packet=pts_time,duration_time",
                                "-of", "csv=p=0", str(path))
        for row in reversed(pout.decode(errors="ignore").split()):
            try:
                parts = [float(x) for x in row.split(",")[:2] if x and x != "N/A"]
            except ValueError:
                continue
            if parts:
                dur = sum(parts)
                break
    return {"duration": dur, "sample_rate": int(s.get("sample_rate") or 44100), "channels": int(s.get("channels") or 2), "codec": s.get("codec_name") or ""}


async def audio_graph(srcs: list[Path], dest: str | Path, graph: str, extra: list[str] | None = None) -> None:
    """Run a filter graph that ends in [a] over `srcs` and encode it by the extension of `dest`."""
    args: list[str] = []
    for s in srcs:
        args += ["-i", str(s)]
    await _ffmpeg(*args, "-filter_complex", graph, "-map", "[a]", "-vn", *(extra or []), *AUDIO_CODECS[Path(dest).suffix.lower()], str(dest))


def _alayout(info: dict[str, Any]) -> str:
    return f"aresample={info['sample_rate']},aformat=sample_fmts=fltp:channel_layouts={'mono' if info['channels'] == 1 else 'stereo'}"


async def cut_audio(src: Path, dest: str | Path, start: float, end: float) -> None:
    await audio_graph([src], dest, f"[0:a]atrim=start={start:.6f}:end={end:.6f},asetpts=PTS-STARTPTS[a]")


async def concat_audio(srcs: list[Path], dest: str | Path, infos: list[dict[str, Any]], gap: float = 0.0) -> None:
    """Join clips end to end at the first one's sample rate and channel layout, with optional silence between them."""
    fc = ""
    for i in range(len(srcs)):
        pad = f",apad=pad_dur={gap:.6f}" if gap > 0 and i < len(srcs) - 1 else ""
        fc += f"[{i}:a]{_alayout(infos[0])}{pad}[a{i}];"
    fc += "".join(f"[a{i}]" for i in range(len(srcs))) + f"concat=n={len(srcs)}:v=0:a=1[a]"
    await audio_graph(srcs, dest, fc)


async def mix_audio(srcs: list[Path], dest: str | Path, infos: list[dict[str, Any]], volumes_db: list[float], offsets: list[float], length: float) -> None:
    """Play clips on top of each other, each with its own volume and start time; output lasts `length` seconds."""
    fc = ""
    for i in range(len(srcs)):
        delay = f",adelay={round(offsets[i] * 1000)}:all=1" if offsets[i] > 0 else ""
        fc += f"[{i}:a]{_alayout(infos[0])},volume={volumes_db[i]:.3f}dB{delay}[a{i}];"
    fc += "".join(f"[a{i}]" for i in range(len(srcs)))
    fc += f"amix=inputs={len(srcs)}:duration=longest:normalize=0,alimiter=limit=0.97,apad=whole_dur={length:.6f},atrim=end={length:.6f}[a]"
    await audio_graph(srcs, dest, fc)


async def adjust_audio(src: Path, dest: str | Path, info: dict[str, Any], *, volume_db: float = 0.0, normalize: bool = False,
                       speed: float = 1.0, fade_in: float = 0.0, fade_out: float = 0.0) -> None:
    chain = []
    if speed != 1.0:
        chain.append(f"atempo={speed:.6f}")
    if normalize:
        chain.append("loudnorm=I=-16:TP=-1.5:LRA=11")
    if volume_db:
        chain.append(f"volume={volume_db:.3f}dB")
    if fade_in > 0:
        chain.append(f"afade=t=in:st=0:d={fade_in:.6f}")
    if fade_out > 0:
        chain.append(f"afade=t=out:st={max(0.0, info['duration'] / speed - fade_out):.6f}:d={fade_out:.6f}")
    # the filters may change the sample rate (loudnorm upsamples): go back to the source's, or the nearest the format can store
    await audio_graph([src], dest, f"[0:a]{','.join(chain) or 'anull'}[a]", ["-ar", str(_out_rate(Path(dest).suffix.lower(), info["sample_rate"]))])


_MP3_RATES = (8000, 11025, 12000, 16000, 22050, 24000, 32000, 44100, 48000)


def _out_rate(ext: str, rate: int) -> int:
    if ext == ".opus":
        return 48000
    if ext == ".mp3":
        return max((r for r in _MP3_RATES if r <= rate), default=_MP3_RATES[0])
    return min(rate, 96000) if ext == ".m4a" else rate


async def set_video_audio(video: Path, dest: str | Path, vinfo: dict[str, Any], audio: Path | None, *, mix: bool = False, volume_db: float = 0.0) -> None:
    """Replace (or mix into, or remove) a video's soundtrack. The picture is copied untouched when the new container can hold
    its codec (re-encoded otherwise, e.g. VP8 WebM or GIF to MP4); the sound is fitted to the video's length."""
    ext, codec = Path(dest).suffix.lower(), vinfo.get("codec") or ""
    if ext == ".mkv" or codec in ("h264", "hevc", "av1", "mpeg4") or (ext == ".mov" and codec in ("prores", "mjpeg")):
        vmap, venc, vfc = "0:v:0", ["-c:v", "copy"], ""
    else:
        vmap, venc, vfc = "[v]", list(_ENC), "[0:v:0]scale=trunc(iw/2)*2:trunc(ih/2)*2[v]"
    if audio is None:
        await _ffmpeg("-i", str(video), *(["-filter_complex", vfc] if vfc else []), "-map", vmap, *venc, "-an", str(dest))
        return
    dur = frame_time(vinfo, vinfo["frames"])
    fc = f"[1:a]volume={volume_db:.3f}dB,aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,apad=whole_dur={dur:.6f},atrim=end={dur:.6f}[n]"
    if mix and vinfo["audio"]:
        fc += f";[0:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo[o];[o][n]amix=inputs=2:duration=longest:normalize=0,alimiter=limit=0.97,atrim=end={dur:.6f}[a]"
    else:
        fc += ";[n]anull[a]"
    if vfc:
        fc += ";" + vfc
    await _ffmpeg("-i", str(video), "-i", str(audio), "-filter_complex", fc, "-map", vmap, "-map", "[a]", *venc, "-c:a", "aac", "-b:a", "192k", str(dest))
