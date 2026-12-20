"""`comfyui-for-dummies install <ComfyUI/custom_nodes>`: copy this node pack into a ComfyUI install."""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
NAME = "ComfyUI-For-Dummies"


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 2 or args[0] != "install":
        print("usage: comfyui-for-dummies install <path to ComfyUI/custom_nodes>")
        return 2
    root = Path(args[1]).expanduser()
    if not root.is_dir():
        print(f"error: {root} is not a directory")
        return 1
    dest = root / NAME
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(HERE, dest, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "cli.py"))
    print(f"Installed to {dest}. Install its dependencies into ComfyUI's Python (aiohttp, beautifulsoup4, Pillow) if missing, then restart ComfyUI.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
