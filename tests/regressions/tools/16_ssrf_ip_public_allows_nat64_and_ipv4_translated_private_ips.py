"""Repro 16: SSRF guard _ip_public / _check_public_url allows NAT64 (64:ff9b::/96) and SIIT (::ffff:0:0/96) IPv6 addresses embedding loopback/private/link-local IPv4s."""
import asyncio, os, sys, tempfile, types
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="dummies-regress-"))
for d in ("input", "output", "temp", "user"):
    (TMP / d).mkdir(parents=True)
fp = types.ModuleType("folder_paths")
fp.get_input_directory = lambda: str(TMP / "input")
fp.get_output_directory = lambda: str(TMP / "output")
fp.get_temp_directory = lambda: str(TMP / "temp")
fp.get_user_directory = lambda: str(TMP / "user")
fp.base_path = str(TMP)
sys.modules["folder_paths"] = fp
os.environ["COMFYUI_DUMMIES_DATA"] = str(TMP / "data")
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[3]))

from dummies import tools


async def main():
    # RFC 6052 Well-Known Prefix NAT64 and RFC 2765 SIIT IPv4-translated addresses
    # embedding loopback (127.0.0.1), link-local cloud metadata (169.254.169.254), and RFC1918 (10.0.0.1).
    urls = [
        "http://[64:ff9b::127.0.0.1]/",
        "http://[64:ff9b::169.254.169.254]/latest/meta-data/",
        "http://[64:ff9b::10.0.0.1]/",
        "http://[::ffff:0:127.0.0.1]/",
        "http://[::ffff:0:169.254.169.254]/",
    ]
    allowed = []
    for u in urls:
        try:
            await tools._check_public_url(u)
            print(f"_check_public_url({u!r}) -> ALLOWED (no PermissionError!)")
            allowed.append(u)
        except PermissionError as e:
            print(f"_check_public_url({u!r}) -> blocked ({e})")

    if not allowed:
        print("PASS: all IPv4-embedding IPv6 private/loopback/link-local addresses were blocked")
        return 0
    print(f"FAIL: SSRF guard allowed {len(allowed)}/{len(urls)} non-public IPv4-embedded IPv6 URLs (e.g. {allowed[0]})!")
    return 1


sys.exit(asyncio.run(main()))
