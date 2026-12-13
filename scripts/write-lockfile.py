#!/usr/bin/env python3
"""Write dist/pyodide-lock.json, bundling a few packages from upstream Pyodide.

PyQt6 is linked into the Pyodide binary, so the lockfile only needs to list
the extra packages we ship next to it (micropip by default). Their wheels and
lockfile entries come from the official Pyodide release with the same version,
so we never hard-code versions or hashes that go stale on a Pyodide bump.

Every wheel is checked against the sha256 in the upstream lockfile. A wheel
already in DIST with the right hash is not downloaded again.

Usage:
    write-lockfile.py DIST --pyodide-version 314.0.8 --python 3.14.2 \\
        --abi-version 2026_0 --platform emscripten_5_0_3 [--package micropip]
"""

import argparse
import hashlib
import json
import sys
import urllib.request
from pathlib import Path

DEFAULT_PACKAGES = ["micropip"]
CDN_URL = "https://cdn.jsdelivr.net/pyodide/v{version}/full/"

# Fields of the lockfile "info" block that must agree with upstream for its
# wheels to be usable with our build.
COMPAT_FIELDS = ("python", "abi_version", "platform")


def fail(msg: str) -> None:
    print(f"write-lockfile: error: {msg}", file=sys.stderr)
    sys.exit(1)


def fetch(url: str) -> bytes:
    try:
        with urllib.request.urlopen(url, timeout=60) as resp:
            return resp.read()
    except Exception as e:  # noqa: BLE001 - report any fetch failure the same way
        fail(f"could not fetch {url}: {e}")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def resolve(names: list[str], upstream: dict) -> list[str]:
    """Return names plus their transitive dependencies, in a stable order."""
    seen: list[str] = []
    stack = list(reversed(names))
    while stack:
        name = stack.pop()
        if name in seen:
            continue
        if name not in upstream:
            fail(f"package {name!r} is not in the upstream lockfile")
        seen.append(name)
        stack.extend(reversed(upstream[name].get("depends", [])))
    return seen


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("dist", type=Path, help="Pyodide dist directory")
    p.add_argument("--pyodide-version", required=True)
    p.add_argument("--python", required=True, help="e.g. 3.14.2")
    p.add_argument("--abi-version", required=True, help="e.g. 2026_0")
    p.add_argument("--platform", required=True, help="e.g. emscripten_5_0_3")
    p.add_argument(
        "--package",
        action="append",
        dest="packages",
        help=f"package to bundle (repeatable, default: {' '.join(DEFAULT_PACKAGES)})",
    )
    p.add_argument(
        "--upstream-url",
        help="base URL of the upstream Pyodide release (default: jsDelivr CDN "
        "for --pyodide-version)",
    )
    args = p.parse_args()

    dist: Path = args.dist
    if not dist.is_dir():
        fail(f"{dist} is not a directory")
    packages = args.packages or DEFAULT_PACKAGES
    base = args.upstream_url or CDN_URL.format(version=args.pyodide_version)
    if not base.endswith("/"):
        base += "/"

    info = {
        "arch": "wasm32",
        "platform": args.platform,
        "version": args.pyodide_version,
        "python": args.python,
        "abi_version": args.abi_version,
    }

    upstream = json.loads(fetch(base + "pyodide-lock.json"))
    mismatched = [
        f"{k}: ours {info[k]!r}, upstream {upstream['info'].get(k)!r}"
        for k in COMPAT_FIELDS
        if upstream["info"].get(k) != info[k]
    ]
    if mismatched:
        fail(
            f"upstream lockfile at {base} does not match this build ("
            + "; ".join(mismatched)
            + ")"
        )

    entries = {}
    for name in resolve(packages, upstream["packages"]):
        entry = upstream["packages"][name]
        dest = dist / entry["file_name"]
        if dest.is_file() and sha256(dest.read_bytes()) == entry["sha256"]:
            print(f"  {entry['file_name']} (already present)")
        else:
            data = fetch(base + entry["file_name"])
            if sha256(data) != entry["sha256"]:
                fail(
                    f"{entry['file_name']}: sha256 {sha256(data)} does not "
                    f"match upstream lockfile {entry['sha256']}"
                )
            dest.write_bytes(data)
            print(f"  {entry['file_name']} (downloaded)")
        entries[name] = entry

    lock = {"info": info, "packages": entries}
    (dist / "pyodide-lock.json").write_text(json.dumps(lock, indent=2) + "\n")
    print(f"Wrote {dist / 'pyodide-lock.json'} ({', '.join(entries)})")


if __name__ == "__main__":
    main()
