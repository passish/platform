"""Summarize licenses from a Syft JSON BOM and flag entries that need review.

Usage: python3 licenses.py SYFT_JSON > summary.json

Flagged modules also list each license with the module-relative file paths Syft read.
Flags: ``none`` (no license found), ``unrecognized`` (license text Syft could not map to
an SPDX ID, reported as a content hash) and ``review`` (copyleft or non-permissive IDs).
Flags are prompts for manual review, not legal conclusions.
"""

import json
import sys
from collections import Counter
from typing import Any

REVIEW_PREFIXES = ("GPL", "LGPL", "AGPL", "EPL", "MPL", "CDDL", "EUPL", "SSPL", "BUSL", "CC-BY")


def licenses_of(artifact: dict[str, Any]) -> list[str]:
    return sorted({lic.get("spdxExpression") or lic["value"] for lic in artifact["licenses"]})


def sources_of(artifact: dict[str, Any]) -> list[dict[str, Any]]:
    """License IDs with the module-relative files Syft read them from (no local paths)."""
    marker = f"@{artifact['version']}/"
    out = []
    for lic in artifact["licenses"]:
        paths = sorted(url.split(marker, 1)[-1] for url in lic.get("urls", []))
        out.append({"license": lic.get("spdxExpression") or lic["value"], "paths": paths})
    return sorted(out, key=lambda x: x["license"])


def summarize(bom: dict[str, Any]) -> dict[str, Any]:
    modules = []
    counts: Counter[str] = Counter()
    for artifact in sorted(bom["artifacts"], key=lambda a: a["name"]):
        found = licenses_of(artifact)
        known = [x for x in found if not x.startswith("sha256:")]
        flags = []
        if not found:
            flags.append("none")
        if len(known) < len(found):
            flags.append("unrecognized")
        if any(x.startswith(REVIEW_PREFIXES) for x in known):
            flags.append("review")
        counts.update(known or ["(none recognized)"])
        entry = {"module": artifact["name"], "version": artifact["version"], "licenses": found}
        if flags:
            entry |= {"flags": flags, "sources": sources_of(artifact)}
        modules.append(entry)
    flagged = [m for m in modules if "flags" in m]
    return {
        "source": {k: bom["source"].get(k) for k in ("name", "version", "type")},
        "modules": len(modules),
        "license_id_counts": dict(counts.most_common()),
        "flagged": flagged,
        "all_modules": modules,
    }


if __name__ == "__main__":
    with open(sys.argv[1]) as handle:
        print(json.dumps(summarize(json.load(handle)), indent=2))
