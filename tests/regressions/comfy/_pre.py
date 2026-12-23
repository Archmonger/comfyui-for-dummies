"""Shared offline preamble for the repro scripts: stub folder_paths, temp data dir, import dummies."""
import os, sys, tempfile, types
from pathlib import Path
TMP = Path(tempfile.mkdtemp(prefix="dummies-regress-"))
for d in ("input", "output", "temp", "user"):
    (TMP / d).mkdir()
fp = types.ModuleType("folder_paths")
fp.get_input_directory = lambda: str(TMP / "input"); fp.get_output_directory = lambda: str(TMP / "output")
fp.get_temp_directory = lambda: str(TMP / "temp"); fp.get_user_directory = lambda: str(TMP / "user"); fp.base_path = str(TMP)
sys.modules["folder_paths"] = fp
os.environ["COMFYUI_DUMMIES_DATA"] = str(TMP / "data")
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[3]))
fails = []
def check(n, ok, ctx=None):
    print(("PASS " if ok else "FAIL ") + n)
    if not ok:
        fails.append(n)
        if ctx is not None:
            print("     ->", ctx)
def done():
    print("ALL OK" if not fails else f"FAILED: {fails}")
    sys.exit(1 if fails else 0)
