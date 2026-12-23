"""Repro 14: media.set_video_audio unconditionally copies video stream (-c:v copy), failing on VP8 .webm or .gif inputs muxed to .mp4."""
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
    webm = TMP / "clip.webm"
    tone = TMP / "tone.wav"
    ff("-f", "lavfi", "-i", "color=c=red:s=160x120:r=24:d=1", "-c:v", "libvpx", str(webm))
    ff("-f", "lavfi", "-i", "sine=f=440:d=1", str(tone))
    info = await media.video_info(webm)

    # Note: t_set_video_audio chooses .mp4 output for any input not in (.mp4, .mov, .mkv) (dummies/tools.py:1358).
    fails = []
    for label, aud, dest in [
        ("replace audio (vp8.webm -> .mp4)", tone, TMP / "with_audio.mp4"),
        ("mute audio (vp8.webm -> .mp4)", None, TMP / "muted.mp4"),
    ]:
        try:
            await media.set_video_audio(webm, dest, info, aud)
            print(f"{label}: OK")
        except Exception as e:
            print(f"{label}: ERROR -> {e}")
            fails.append(label)

    if not fails:
        print("PASS: set_video_audio handled VP8 .webm -> .mp4")
        return 0
    print(f"FAIL: media.set_video_audio failed with -c:v copy on VP8 .webm -> .mp4: {', '.join(fails)}")
    return 1


sys.exit(asyncio.run(main()))
