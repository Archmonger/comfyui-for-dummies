"""Repro 12: media.adjust_audio forces '-ar <input_sample_rate>', breaking .opus (44.1kHz) and .mp3 (96kHz) outputs."""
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
    wav44 = TMP / "song_44100.wav"
    wav96 = TMP / "hi_96000.wav"
    ff("-f", "lavfi", "-i", "sine=f=440:r=44100:d=1", str(wav44))
    ff("-f", "lavfi", "-i", "sine=f=440:r=96000:d=1", str(wav96))

    i44 = await media.audio_info(wav44)
    i96 = await media.audio_info(wav96)

    # Control: cut_audio to .opus works because it lets ffmpeg resample 44100 -> 48000 for libopus
    await media.cut_audio(wav44, TMP / "cut_ok.opus", 0.0, 0.5)
    print("control cut_audio(44.1kHz WAV -> .opus): OK")

    fails = []
    for label, src, dest, info in [
        ("adjust_audio(44.1kHz WAV -> .opus)", wav44, TMP / "adj.opus", i44),
        ("adjust_audio(96kHz WAV -> .mp3)", wav96, TMP / "adj.mp3", i96),
    ]:
        try:
            await media.adjust_audio(src, dest, info, volume_db=3.0)
            print(f"{label}: OK")
        except Exception as e:
            print(f"{label}: ERROR -> {e}")
            fails.append(label)

    if not fails:
        print("PASS: adjust_audio succeeded for all supported AUDIO_CODECS")
        return 0
    print(f"FAIL: media.adjust_audio failed on supported output codecs due to hardcoded '-ar {i44['sample_rate']}' / '-ar {i96['sample_rate']}': {', '.join(fails)}")
    return 1


sys.exit(asyncio.run(main()))
