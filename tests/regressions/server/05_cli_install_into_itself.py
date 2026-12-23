"""`comfyui-for-dummies install <custom_nodes>` run from a copy that already IS <custom_nodes>/ComfyUI-For-Dummies
(README's alternative install: git clone into custom_nodes; later the user runs the documented install command from there,
e.g. `python cli.py install ..` to "reinstall/update"). cli.py rmtree()s the destination - which is its own source - first."""
import shutil, subprocess, sys, tempfile
from pathlib import Path
REPO = Path(__file__).resolve().parents[3]
fails = []
def check(n, ok):
    print(("PASS " if ok else "FAIL ") + n); ok or fails.append(n)
tmp = Path(tempfile.mkdtemp(prefix="dummies-regress-"))
cn = tmp / "ComfyUI" / "custom_nodes"; cn.mkdir(parents=True)
pack = cn / "ComfyUI-For-Dummies"
shutil.copytree(REPO, pack, ignore=shutil.ignore_patterns(".git", "__pycache__", "dist", ".venv", "docs", "tests"))
before = sorted(p.name for p in pack.iterdir())
print("installed pack before:", before)
r = subprocess.run([sys.executable, str(pack / "cli.py"), "install", str(cn)], capture_output=True, text=True)
print("exit code:", r.returncode, "| stdout:", r.stdout.strip()[:150], "| stderr tail:", r.stderr.strip().splitlines()[-1:] )
print("pack dir exists after:", pack.exists(), "| contents:", sorted(p.name for p in pack.iterdir()) if pack.exists() else None)
check("install exits cleanly (0, or a refusal message without traceback)", r.returncode in (0, 1) and "Traceback" not in r.stderr)
check("the node pack still exists after 'installing' onto itself", (pack / "__init__.py").exists() and (pack / "dummies" / "routes.py").exists())
shutil.rmtree(tmp, ignore_errors=True)
print("ALL OK" if not fails else f"FAILED: {fails}"); sys.exit(1 if fails else 0)
