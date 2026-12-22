"""Offline test of the audio editing tools (needs ffmpeg/ffprobe on this machine)."""
import asyncio, os, subprocess, sys, tempfile, types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="dummies-aud-"))
for d in ("input", "output", "temp", "user"):
    (TMP / d).mkdir(parents=True)
fp = types.ModuleType("folder_paths")
fp.get_input_directory = lambda: str(TMP / "input"); fp.get_output_directory = lambda: str(TMP / "output")
fp.get_temp_directory = lambda: str(TMP / "temp"); fp.get_user_directory = lambda: str(TMP / "user"); fp.base_path = str(TMP)
sys.modules["folder_paths"] = fp
os.environ["COMFYUI_DUMMIES_DATA"] = str(TMP / "data")
sys.path.insert(0, str(ROOT))
from dummies import media, tools

fails = []
def check(n, ok):
    print(("PASS " if ok else "FAIL ") + n); ok or fails.append(n)

OUT = TMP / "output"
def ff(*args):
    subprocess.run(["ffmpeg", "-y", "-v", "error", *args], check=True)

def peak(path):
    r = subprocess.run(["ffmpeg", "-v", "info", "-i", str(path), "-af", "volumedetect", "-f", "null", "-"], capture_output=True, text=True)
    return float(r.stderr.split("max_volume:")[1].split("dB")[0])

async def main():
    ff("-f", "lavfi", "-i", "sine=f=440:d=10:r=44100", "-af", "volume=-12dB", str(OUT / "a.wav"))
    ff("-f", "lavfi", "-i", "sine=f=880:d=4:r=48000", "-ac", "2", "-af", "volume=-12dB", str(OUT / "b.mp3"))
    ff("-f", "lavfi", "-i", "color=c=black:s=320x240:r=24:d=3", "-f", "lavfi", "-i", "sine=f=300:d=3", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(OUT / "v.mp4"))
    ff("-f", "lavfi", "-i", "color=c=black:s=320x240:r=24:d=3", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(OUT / "mute.mp4"))
    ctx = tools.ToolContext("c1", {}, lambda p: asyncio.sleep(0))
    call = lambda n, a: tools.REGISTRY[n].handler(ctx, a)
    info = lambda rel: media.audio_info(OUT / rel)
    near = lambda x, y, tol=0.06: abs(x - y) <= tol

    r = await call("trim_audio", {"path": "output:a.wav", "start_seconds": 2, "end_seconds": 5.5})
    i = await info("edits/a_trim.wav")
    check(f"trim {i['duration']}", not r.is_error and near(i["duration"], 3.5, 0.01) and r.display[0]["kind"] == "audio")
    r = await call("trim_audio", {"path": "output:a.wav", "start_seconds": 2, "end_seconds": 5.5})
    check("trim never overwrites", (OUT / "edits/a_trim_2.wav").exists())
    check("trim whole rejected", (await call("trim_audio", {"path": "output:a.wav"})).is_error)
    check("trim empty rejected", (await call("trim_audio", {"path": "output:a.wav", "start_seconds": 8, "end_seconds": 3})).is_error)

    r = await call("split_audio", {"path": "output:a.wav", "at_seconds": [3, 7.5]})
    durs = [(await info(f"edits/a_part{k}.wav"))["duration"] for k in (1, 2, 3)]
    check(f"split {durs}", not r.is_error and len(r.display) == 3 and all(near(x, y, 0.01) for x, y in zip(durs, [3, 4.5, 2.5])))
    check("split out of range rejected", (await call("split_audio", {"path": "output:a.wav", "at_seconds": [12]})).is_error)

    r = await call("join_audio", {"paths": ["output:a.wav", "output:b.mp3"], "gap_seconds": 1})
    i = await info("edits/a_joined.wav")
    check(f"join {i}", not r.is_error and near(i["duration"], 15) and i["sample_rate"] == 44100 and i["channels"] == 1)
    check("join needs two", (await call("join_audio", {"paths": ["output:a.wav"]})).is_error)

    r = await call("mix_audio", {"paths": ["output:b.mp3", "output:a.wav"], "volumes_db": [0, -6], "start_seconds": [0, 2], "filename": "mixed.flac"})
    i = await info("edits/mixed.flac")
    check(f"mix {i}", not r.is_error and near(i["duration"], 12) and i["channels"] == 2 and i["codec"] == "flac")
    r = await call("mix_audio", {"paths": ["output:b.mp3", "output:a.wav"], "length": "first", "filename": "mixed_first.wav"})
    check("mix length first", not r.is_error and near((await info("edits/mixed_first.wav"))["duration"], 4))

    r = await call("adjust_audio", {"path": "output:a.wav", "volume_db": 6, "fade_in_seconds": 1, "fade_out_seconds": 1})
    pk = peak(OUT / "edits/a_adjusted.wav")
    src = peak(OUT / "a.wav")
    check(f"volume +6 dB peak {src} -> {pk}", not r.is_error and near(pk - src, 6, 0.5))
    r = await call("adjust_audio", {"path": "output:a.wav", "speed": 2, "filename": "fast"})
    i = await info("edits/fast.wav")
    check(f"speed x2 {i}", not r.is_error and near(i["duration"], 5) and i["sample_rate"] == 44100)
    r = await call("adjust_audio", {"path": "output:a.wav", "normalize": True, "filename": "norm.wav"})
    i = await info("edits/norm.wav")
    check(f"normalize {i}", not r.is_error and near(i["duration"], 10) and i["sample_rate"] == 44100)
    check("adjust nothing rejected", (await call("adjust_audio", {"path": "output:a.wav"})).is_error)
    check("adjust speed range", (await call("adjust_audio", {"path": "output:a.wav", "speed": 5})).is_error)

    for fmt in ("mp3", "flac", "ogg", "m4a", "opus", "wav"):
        r = await call("convert_audio", {"path": "output:a.wav", "format": fmt, "filename": f"conv_{fmt}"})
        ok = not r.is_error and (OUT / f"edits/conv_{fmt}.{fmt}").exists() and near((await info(f"edits/conv_{fmt}.{fmt}"))["duration"], 10, 0.15)
        check(f"convert {fmt}", ok)
    r = await call("convert_audio", {"path": "output:v.mp4", "format": "mp3"})
    check("extract soundtrack from video", not r.is_error and near((await info("edits/v.mp3"))["duration"], 3, 0.15))
    check("no audio rejected", (await call("convert_audio", {"path": "output:mute.mp4", "format": "mp3"})).is_error)
    check("bad format rejected", (await call("convert_audio", {"path": "output:a.wav", "format": "exe"})).is_error)

    r = await call("set_video_audio", {"path": "output:mute.mp4", "audio": "output:a.wav"})
    vi = await media.video_info(OUT / "edits/mute_audio.mp4")
    check(f"add audio {vi}", not r.is_error and vi["audio"] and vi["frames"] == 72 and near((await info("edits/mute_audio.mp4"))["duration"], 3, 0.1))
    r = await call("set_video_audio", {"path": "output:v.mp4", "audio": "output:b.mp3", "mix": True, "volume_db": -6, "filename": "vmix"})
    vi = await media.video_info(OUT / "edits/vmix.mp4")
    check("mix into video", not r.is_error and vi["audio"] and vi["frames"] == 72)
    r = await call("set_video_audio", {"path": "output:v.mp4"})
    vi = await media.video_info(OUT / "edits/v_silent.mp4")
    check("mute video", not r.is_error and not vi["audio"] and vi["frames"] == 72)
    check("mute silent rejected", (await call("set_video_audio", {"path": "output:mute.mp4"})).is_error)
    check("originals untouched", (await info("a.wav"))["duration"] == 10.0)

asyncio.run(main())
print("ALL OK" if not fails else f"FAILED: {fails}")
sys.exit(1 if fails else 0)
