"""Repro 13: media.cut_video fails when cutting a segment past the end of a shorter audio track (missing apad before atrim)."""
import asyncio, subprocess, sys, tempfile
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="dummies-regress-"))
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[3]))

from dummies import media


def ff(*args):
    r = subprocess.run(["ffmpeg", "-y", "-v", "error", *args], capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(r.stderr)


async def main():
    # 4-second video (96 frames @ 24fps) whose audio track is only 1 second long
    src = TMP / "short_audio.mp4"
    ff(
        "-f", "lavfi", "-i", "color=c=green:s=160x120:r=24:d=4",
        "-f", "lavfi", "-i", "sine=f=440:d=1",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
        str(src),
    )
    info = await media.video_info(src)
    print(f"source video_info: {info}")

    # Trim frames [48, 90) (seconds 2.0 to 3.75) — valid video frames, past the 1.0s audio track
    dest = TMP / "trimmed.mp4"
    try:
        await media.cut_video(src, dest, 48, 90, info)
        out_info = await media.video_info(dest)
        print(f"PASS: cut_video succeeded: {out_info}")
        return 0
    except Exception as e:
        print(f"FAIL: media.cut_video(48, 90) on 96-frame video with 1s audio crashed: {e}")
        return 1


sys.exit(asyncio.run(main()))
