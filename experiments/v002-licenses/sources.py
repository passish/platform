"""Fetch flagged Go module sources and record exact file evidence for license review.

Usage: python3 -I sources.py TARGETS_JSON GO_SUM CACHE_DIR > sources.json

Each module zip is downloaded from proxy.golang.org into CACHE_DIR, which must not exist
yet. Its Go ``h1:`` directory hash is compared with the ``go.sum`` line Dapr committed at
the release tag, and the listed files are hashed. ``go_headers`` lists every ``.go`` file
with no license or copyright line in its first 30 lines. Output holds module-relative
paths and proxy URLs only. It records evidence for review and states no legal conclusion.
"""

import base64
import hashlib
import json
import sys
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

PROXY = "https://proxy.golang.org"
LICENSE_NAMES = ("LICENSE", "LICENCE", "COPYING", "NOTICE")
HEADER_MARKERS = ("license", "copyright", "spdx-license-identifier")


def escape(path: str) -> str:
    """Module proxy case encoding: an upper-case letter becomes ``!`` and its lower case."""
    return "".join(f"!{c.lower()}" if c.isupper() else c for c in path)


def h1(archive: zipfile.ZipFile) -> str:
    """Go ``dirhash.Hash1`` over the files of a module zip."""
    lines = []
    for name in sorted(n for n in archive.namelist() if not n.endswith("/")):
        lines.append(f"{hashlib.sha256(archive.read(name)).hexdigest()}  {name}\n")
    return "h1:" + base64.b64encode(hashlib.sha256("".join(lines).encode()).digest()).decode()


def go_sum_hashes(go_sum: Path) -> dict[str, str]:
    hashes = {}
    for line in go_sum.read_text().splitlines():
        mod, ver, digest = line.split()
        if not ver.endswith("/go.mod"):
            hashes[f"{mod}@{ver}"] = digest
    return hashes


def missing_headers(archive: zipfile.ZipFile, prefix: str) -> dict[str, Any]:
    go_files = sorted(n for n in archive.namelist() if n.endswith(".go"))
    missing = []
    for name in go_files:
        head = archive.read(name).decode(errors="replace").splitlines()[:30]
        if not any(m in line.lower() for line in head for m in HEADER_MARKERS):
            missing.append(name.removeprefix(prefix))
    return {"go_files": len(go_files), "without_license_or_copyright_line": missing}


def inspect(target: dict[str, Any], expected: dict[str, str], cache: Path) -> dict[str, Any]:
    key = f"{target['module']}@{target['version']}"
    url = f"{PROXY}/{escape(target['module'])}/@v/{escape(target['version'])}.zip"
    dest = cache / (hashlib.sha256(key.encode()).hexdigest()[:16] + ".zip")
    with urllib.request.urlopen(url, timeout=120) as response:
        dest.write_bytes(response.read())
    prefix = f"{key}/"
    with zipfile.ZipFile(dest) as archive:
        computed = h1(archive)
        names = set(archive.namelist())
        relative = [n.removeprefix(prefix) for n in names]
        root_license_files = sorted(
            r for r in relative if "/" not in r and r.startswith(LICENSE_NAMES)
        )
        files = []
        for rel in target["files"]:
            name = prefix + rel
            if name not in names:
                files.append({"path": rel, "present": False})
                continue
            data = archive.read(name)
            files.append(
                {
                    "path": rel,
                    "present": True,
                    "bytes": len(data),
                    "sha256": hashlib.sha256(data).hexdigest(),
                    "lines": len(data.splitlines()),
                }
            )
        result: dict[str, Any] = {
            "module": target["module"],
            "version": target["version"],
            "zip_url": url,
            "zip_sha256": hashlib.sha256(dest.read_bytes()).hexdigest(),
            "h1": computed,
            "go_sum_h1": expected.get(key),
            "h1_matches_go_sum": expected.get(key) == computed,
            "root_license_files": root_license_files,
            "files": files,
        }
        if target.get("go_headers"):
            result["go_headers"] = missing_headers(archive, prefix)
    return result


def main(targets_path: str, go_sum_path: str, cache_dir: str) -> None:
    cache = Path(cache_dir)
    cache.mkdir()  # refuses an existing path
    targets = json.loads(Path(targets_path).read_text())
    expected = go_sum_hashes(Path(go_sum_path))
    results = [inspect(t, expected, cache) for t in targets]
    print(json.dumps({"proxy": PROXY, "modules": results}, indent=2))


if __name__ == "__main__":
    main(*sys.argv[1:4])
