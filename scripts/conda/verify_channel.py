#!/usr/bin/env python3
"""Verify repodata.json sha256 entries match .conda files on disk."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def packages_from_repodata(data: dict) -> dict[str, dict]:
    if "packages" in data:
        return data["packages"]
    if "packages.conda" in data:
        return data["packages.conda"]
    return {}


def verify_subdir(subdir: Path) -> int:
    repodata_path = subdir / "repodata.json"
    if not repodata_path.is_file():
        print(f"SKIP {subdir}: no repodata.json")
        return 0

    data = json.loads(repodata_path.read_text())
    packages = packages_from_repodata(data)
    errors = 0
    for name, meta in sorted(packages.items()):
        artifact = subdir / name
        if not artifact.is_file():
            print(f"FAIL {subdir.name}/{name}: listed in repodata but missing on disk")
            errors += 1
            continue
        expected = meta.get("sha256")
        if not expected:
            print(f"WARN {subdir.name}/{name}: no sha256 in repodata")
            continue
        actual = sha256_file(artifact)
        if actual != expected:
            print(f"FAIL {subdir.name}/{name}: repodata sha256 mismatch")
            print(f"      repodata: {expected}")
            print(f"      on disk:  {actual}  ({artifact.stat().st_size} bytes)")
            errors += 1
    return errors


def main() -> int:
    if len(sys.argv) != 2:
        print(f"usage: {sys.argv[0]} <channel-root>", file=sys.stderr)
        return 2
    root = Path(sys.argv[1])
    if not root.is_dir():
        print(f"channel root not found: {root}", file=sys.stderr)
        return 2

    total = 0
    for sub in ("linux-64", "noarch"):
        subdir = root / sub
        if subdir.is_dir():
            total += verify_subdir(subdir)

    if total:
        print(f"\n{total} hash mismatch(es); run: conda index {root}", file=sys.stderr)
        return 1
    print(f"OK: repodata matches artifacts under {root}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
