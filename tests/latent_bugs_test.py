"""Offline regression tests for the latent bugs fixed in the second code review. Every script in tests/regressions/ proves one
bug: it exits 1 while the bug exists and 0 once it is fixed. This runs them all, each in its own process and temp folder.

    python tests/latent_bugs_test.py [name-filter ...]

The image/video/audio scripts need ffmpeg, the Markdown ones need node. The browser scripts (tests/regressions/frontend/*.py)
drive the real page in headless Chromium and are skipped unless Playwright is importable:

    uv run --with aiohttp --with beautifulsoup4 --with pillow --with playwright python tests/latent_bugs_test.py
"""
import importlib.util, os, shutil, subprocess, sys, tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent / "regressions"
only = sys.argv[1:]
have = {"node": bool(shutil.which("node")), "ffmpeg": bool(shutil.which("ffmpeg") and shutil.which("ffprobe")),
        "playwright": importlib.util.find_spec("playwright") is not None}
passed, failed, skipped = [], [], []
for f in sorted(p for p in HERE.glob("*/*") if p.suffix in (".py", ".mjs") and not p.name.startswith("_") and p.name != "harness.py"):
    name = f"{f.parent.name}/{f.name}"
    if only and not any(x in name for x in only):
        continue
    need = "node" if f.suffix == ".mjs" else "playwright" if f.parent.name == "frontend" else "ffmpeg" if f.parent.name == "tools" else None
    if need and not have[need]:
        skipped.append(name); print(f"SKIP {name} (needs {need})"); continue
    tmp = tempfile.mkdtemp(prefix="dummies-regress-run-")   # the scripts make their temp folders in here: removed afterwards
    try:
        r = subprocess.run(["node", str(f)] if f.suffix == ".mjs" else [sys.executable, str(f)], capture_output=True, text=True, timeout=600,
                           cwd=f.parent, env={**os.environ, "TMPDIR": tmp, "PYTHONDONTWRITEBYTECODE": "1"})
        ok, out = r.returncode == 0, r.stdout + r.stderr
    except subprocess.TimeoutExpired as e:
        ok, out = False, f"timed out after {e.timeout:.0f}s"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    (passed if ok else failed).append(name)
    print(("PASS " if ok else "FAIL ") + name)
    if not ok:
        print("\n".join("     " + l for l in out.strip().splitlines()[-25:]))
print(f"\n{len(passed)} passed, {len(failed)} failed, {len(skipped)} skipped")
if failed:
    print("FAILED:", ", ".join(failed))
sys.exit(1 if failed or not passed else 0)
