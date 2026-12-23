"""Repro 18: media.video_for_native transcode fails on odd-width yuv420p inputs and omits -pix_fmt yuv420p (producing yuv444p from GIFs)."""
import asyncio, base64, json, subprocess, sys, tempfile
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="dummies-regress-"))
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[3]))

from PIL import Image
from dummies import media


def ff(*args):
    r = subprocess.run(["ffmpeg", "-y", "-v", "error", *args], capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(r.stderr)


async def main():
    # 1. Small odd-width .mkv (VP9 yuv420p, 321x180) enters the transcode branch because .mkv is not in (.mp4, .webm, .mov).
    odd_mkv = TMP / "odd_321x180.mkv"
    ff("-f", "lavfi", "-i", "color=c=red:s=321x180:r=16:d=1", "-c:v", "libvpx-vp9", "-pix_fmt", "yuv420p", str(odd_mkv))

    # 2. Animated GIF also enters the transcode branch; without -pix_fmt yuv420p libx264 encodes High 4:4:4 Predictive (yuv444p).
    gif = TMP / "anim.gif"
    imgs = [Image.new("RGB", (100, 80), c) for c in [(255, 0, 0), (0, 255, 0), (0, 0, 255)]]
    imgs[0].save(gif, save_all=True, append_images=imgs[1:], duration=200, loop=0)

    fails = []
    try:
        await media.video_for_native(odd_mkv)
        print("video_for_native(odd_321x180.mkv): OK")
    except Exception as e:
        print(f"video_for_native(odd_321x180.mkv): ERROR -> {e}")
        fails.append("video_for_native failed on odd-width (321x180) yuv420p .mkv because scale='min(854,iw)':-2 leaves width odd")

    mime, b64 = await media.video_for_native(gif)
    out_mp4 = TMP / "from_gif.mp4"
    out_mp4.write_bytes(base64.b64decode(b64))
    pr = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=profile,pix_fmt", "-print_format", "json", str(out_mp4)],
        capture_output=True, text=True, check=True,
    )
    stream = json.loads(pr.stdout)["streams"][0]
    print(f"video_for_native(anim.gif): mime={mime}, stream={stream}")
    if stream.get("pix_fmt") != "yuv420p":
        fails.append(f"video_for_native(anim.gif) emitted pix_fmt={stream.get('pix_fmt')} ({stream.get('profile')}) instead of yuv420p")

    if not fails:
        print("PASS: video_for_native handled odd width and emitted yuv420p")
        return 0
    for f in fails:
        print(f"FAIL: {f}")
    return 1


sys.exit(asyncio.run(main()))
