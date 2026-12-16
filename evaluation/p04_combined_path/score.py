"""Scoring for #138 stage 2: observed rows against expectations fixed before measurement.

The rows come from ``run.py``. Expectations come from ``protocol.json`` and, for the
#132 controls and probes, from the frozen #132 protocol and 1.1 manifest. They are read
only here, after every row is recorded. A missing expected row, an unexpected row and a
nonrun each fail their check. Nothing is inferred from a control's name beyond looking
up its expectation; reasons and guards are read from the recorded refusal.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

from evaluation.p04_combined_path.run import (
    REFUSALS_MANIFEST,
    REFUSALS_PROTOCOL,
    frozen_here,
    manifests_unchanged,
)
from experiments.p04_refusals.model import PREREG3

Row = dict[str, Any]
CHECKS = tuple(f"K{i}" for i in range(1, 12))
FIELDS = ("result", "stage", "reason", "gate", "typed", "status", "completion", "attempts",
          "calls", "unchanged", "logged")  # fmt: skip


def refusals_expected() -> dict[str, dict[str, Any]]:
    """#132 C01-C24 (stage, reason) and 1.1 probes (stage, reason, dimensions)."""
    controls = json.loads(REFUSALS_PROTOCOL.read_text())["controls"]
    probes = json.loads(REFUSALS_MANIFEST.read_text())["regressions"]["probes"]
    found = {k: {"result": "refused", "stage": v["stage"], "reason": v["reason"]}
             for k, v in controls.items()}  # fmt: skip
    for k, v in probes.items():
        found[k] = {"result": "refused", "stage": v["stage"], "reason": v["reason"],
                    "dimensions": sorted(v["dimensions"])}  # fmt: skip
    return found


def _fields(observed: Mapping[str, Any], want: Mapping[str, Any]) -> bool:
    for name in FIELDS:
        if name in want and observed.get(name) != want[name]:
            return False
    if "guards" in want and observed.get("guards") != sorted(want["guards"]):
        return False
    if "guards_include" in want and not set(want["guards_include"]) <= set(
        observed.get("guards", ())
    ):
        return False
    if "holds_include" in want and not set(want["holds_include"]) <= set(observed.get("holds", ())):
        return False
    if "reason_in" in want and observed.get("reason") not in want["reason_in"]:
        return False
    if "dimensions" in want and observed.get("dimensions") != want["dimensions"]:
        return False
    if "bound_digests" in want and any(d != "" for d in observed.get("bound_digests", ["x"])):
        return False
    return True


def _path(observed: Mapping[str, Any], want: Mapping[str, Any]) -> bool:
    basis = "template_classification" if observed.get("template") else "recorded_verification"
    affirmative = ["matched", "none", "none", "confirmed"]
    assessments = observed.get("assessments", [])
    return bool(
        observed.get("stages") == want["stages"]
        and observed.get("gates") == ["proceed"]
        and observed.get("consistent") is True
        and observed.get("dispatch_digests") is True
        and observed.get("advanced") is True
        and observed.get("refusals") == 0
        and observed.get("promotions") == 1
        and observed.get("failed_status") == "inconclusive"
        and observed.get("twin_candidate") is True
        and len(assessments) == 2
        and all(
            a.get("sealed") == "verified"
            and a.get("basis") == basis
            and a.get("values") == affirmative
            and (not observed.get("template") or a.get("detail") == "effect_confirmed")
            for a in assessments
        )
    )


def _fault(observed: Mapping[str, Any], want: Mapping[str, Any]) -> bool:
    """Refused at approval, state unchanged; by the faulty run's sealed verdict."""
    if not _fields(observed, {"result": "refused", "stage": "approval", "unchanged": True}):
        return False
    faulty = observed.get("faulty", {})
    if faulty.get("sealed") == "verified":
        values = dict(zip(("role", "rejection", "regression", "effect"),
                          faulty.get("values", ()), strict=False))  # fmt: skip
        detected = any(values.get(k) in v for k, v in want["detected"].items())
        return bool(
            "evidence" in observed.get("guards", ())
            and observed.get("reason") in ("unclassified", "ambiguous")
            and detected
        )
    return observed.get("reason") in want["otherwise"]


def match(observed: Mapping[str, Any], want: Mapping[str, Any] | None) -> bool:
    if want is None or "nonrun" in observed:
        return False
    if want.get("matcher") == "path":
        return _path(observed, want)
    if want.get("matcher") == "fault":
        before = want.get("before_contact")
        if before is not None and observed.get("stage") == "dispatch":
            return _fields(observed, before)
        return _fault(observed, want)
    return _fields(observed, want)


def expected_controls(
    document: Mapping[str, Any], journeys: Mapping[str, Mapping[str, Any]]
) -> dict[str, dict[str, Any]]:
    """Every control the protocol expects for these journeys, with its expectation."""
    found: dict[str, dict[str, Any]] = {}
    names = [n for controls in document["controls"].values() for n in controls]
    if len(names) != len(set(names)):
        raise ValueError("protocol control names must be unique across checks")
    for check, controls in document["controls"].items():
        for name, want in controls.items():
            when = want.get("when")
            if "{journey}" not in name:
                found[name] = {**want, "check": check}
                continue
            for journey, flags in journeys.items():
                if when and not flags[when]:
                    continue
                found[name.replace("{journey}", journey)] = {**want, "check": check}
    for name, want in refusals_expected().items():
        found[name] = {**want, "check": "K10"}
    return found


def score_target(
    rows: list[Row], document: Mapping[str, Any], journeys: Mapping[str, Mapping[str, Any]]
) -> dict[str, Any]:
    expected = expected_controls(document, journeys)
    scored: list[Row] = []
    seen: dict[str, int] = {}
    for row in rows:
        want = expected.get(row["control"])
        seen[row["control"]] = seen.get(row["control"], 0) + 1
        scored.append({**row, "match": match(row["observed"], want)})
    missing = sorted(k for k in set(expected) - set(seen) if not expected[k].get("optional"))
    unexpected = sorted(set(seen) - set(expected))
    repeated = sorted(k for k, n in seen.items() if n > 1)
    checks: dict[str, bool] = {}
    for check in CHECKS[:10]:
        mine = [r for r in scored if r["check"] == check or expected.get(r["control"], {})
                .get("check") == check]  # fmt: skip
        wanted = [k for k, v in expected.items() if v["check"] == check]
        checks[check] = (
            bool(mine) and all(r["match"] for r in mine) and not any(k in missing for k in wanted)
        )
    refused = {
        r["control"]: r["observed"].get("reason")
        for r in scored
        if r["match"] and r["control"] in refusals_expected()
    }
    nine = {str(reason): any(v == str(reason) for v in refused.values()) for reason in
            sorted(PREREG3)}  # fmt: skip
    checks["K10"] = checks["K10"] and all(nine.values())
    # a repeated or unexpected control name is a harness defect: it fails every check
    if repeated or unexpected:
        checks = dict.fromkeys(checks, False)
    sources: dict[str, int] = {}
    for r in scored:
        sources[r["source"]] = sources.get(r["source"], 0) + 1
    return {
        "checks": checks,
        "rows": scored,
        "missing": missing,
        "unexpected": unexpected,
        "repeated": repeated,
        "nonruns": [r["control"] for r in scored if "nonrun" in r["observed"]],
        "nine": nine,
        "sources": sources,
    }


def score(
    passes: Sequence[Mapping[str, list[Row]]],
    document: Mapping[str, Any],
    journeys: Mapping[str, Mapping[str, Mapping[str, Any]]],
) -> dict[str, Any]:
    first = passes[0]
    targets = {name: score_target(rows, document, journeys[name]) for name, rows in first.items()}
    checks = {c: all(t["checks"][c] for t in targets.values()) for c in CHECKS[:10]}
    pinned = manifests_unchanged()
    here = frozen_here()
    identical = (
        all(p == first for p in passes[1:]) and len(passes) == document["measurement"]["passes"]
    )
    checks["K11"] = all(pinned.values()) and here is not None and all(here.values()) and identical
    return {
        "protocol": document["contract"],
        "checks": checks,
        "targets": targets,
        "k11": {"manifests": pinned, "freeze": here, "passes_identical": identical,
                "passes": len(passes)},
    }  # fmt: skip
