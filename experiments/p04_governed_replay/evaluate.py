"""Standalone as-of evaluator for p04-governed-replay-1.1 (#134), offline and deterministic.

Usage from the repository root::

    uv run --frozen python -m experiments.p04_governed_replay.evaluate           # compare
    uv run --frozen python -m experiments.p04_governed_replay.evaluate --write   # rewrite

Deviation: this follow-up was designed after the p04-governed-replay-1 G8 failure was
observed. It changes no original file and never turns G8 into a pass. Expected values
come only from ``expectations-1.1.json``, which was derived by hand and frozen before
this evaluator ran on either target. The evaluator compares; it never derives an
expected answer from system history. The original checks are read from the unchanged
``evidence/results.json`` and reported separately, verbatim.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from typing import Any

from experiments.p04_clarification.mapping import format_rule
from experiments.p04_governed_replay.scenario import CASES, Case
from experiments.p04_governed_replay.timeline import Observed, drive, late_rule

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
EXPECTATIONS = json.loads((HERE / "expectations-1.1.json").read_text())
ORIGINAL = HERE / "evidence" / "results.json"
EVIDENCE = HERE / "evidence" / "results-1.1.json"
CHECKS = tuple(f"H{i}" for i in range(1, 8))
NAMED = ((7, 16), (8, 15), (8, 16))


def _rule(case: Case, role: str | None) -> str | None:
    return None if role is None else format_rule(late_rule(case, role))


def coordinates(timeline: str) -> list[tuple[int, int]]:
    return [(p["effective"], p["recorded"]) for p in EXPECTATIONS["timelines"][timeline]["probes"]]


def compare_probes(
    case: Case, expected: list[dict[str, Any]], observed: list[dict[str, Any]]
) -> list[str]:
    """Every probe must match on coordinates, revision identity and rule value."""
    if len(expected) != len(observed):
        return [f"{len(observed)} probes observed, {len(expected)} expected"]
    found = []
    for want, got in zip(expected, observed, strict=True):
        place = f"({want['effective']},{want['recorded']})"
        if (want["effective"], want["recorded"]) != (got["effective"], got["recorded"]):
            found.append(f"{place}: probed at ({got['effective']},{got['recorded']})")
        if want["revision"] != got["revision"]:
            found.append(f"{place}: revision {got['revision']}, expected {want['revision']}")
        if _rule(case, want["rule"]) != got["rule"]:
            found.append(f"{place}: rule {got['rule']}, expected {_rule(case, want['rule'])}")
    return found


def compare_rules_only(
    case: Case, expected: list[dict[str, Any]], observed: list[dict[str, Any]]
) -> list[str]:
    """A deliberately weak comparator used only as a control: rule values, no revisions."""
    return [
        f"({w['effective']},{w['recorded']})"
        for w, g in zip(expected, observed, strict=True)
        if _rule(case, w["rule"]) != g["rule"]
    ]


def compare_timeline(case: Case, timeline: str, observed: Observed) -> list[str]:
    want = EXPECTATIONS["timelines"][timeline]
    found = [
        f"tick {step}: {observed.ticks.get(step)}, expected {tick}"
        for step, tick in want["ticks"].items()
        if observed.ticks.get(step) != tick
    ]
    if set(observed.ticks) != set(want["ticks"]):
        found.append("observed steps differ from the expected steps")
    feedback = sum(entry["action"] == "feedback" for entry in observed.log)
    if feedback != want["feedback_entries"]:
        found.append(f"{feedback} feedback entries, expected {want['feedback_entries']}")
    found += compare_history(case, want["history"], observed.history)
    found += compare_probes(case, want["probes"], observed.probes)
    return found


def compare_history(
    case: Case, expected: list[dict[str, Any]], observed: list[dict[str, Any]]
) -> list[str]:
    if len(expected) != len(observed):
        return [f"{len(observed)} revisions observed, {len(expected)} expected"]
    found = []
    for want, got in zip(expected, observed, strict=True):
        for field in ("revision", "effective", "recorded", "expires"):
            if want[field] != got[field]:
                found.append(
                    f"revision {want['revision']} {field}: {got[field]}, expected {want[field]}"
                )
        if _rule(case, want["rule"]) != got["rule"]:
            found.append(f"revision {want['revision']} rule: {got['rule']}")
    return found


def _observe(case: Case, timeline: str, probes: list[tuple[int, int]] | None = None) -> Observed:
    role = EXPECTATIONS["timelines"][timeline]["late_feedback_rule"]
    return drive(
        case, late_rule(case, role), probes if probes is not None else coordinates(timeline)
    )


def evaluate(case: Case, original: dict[str, Any]) -> dict[str, Any]:
    """H1-H6 on one target."""
    t1, t2 = _observe(case, "T1"), _observe(case, "T2")
    mismatches = {"T1": compare_timeline(case, "T1", t1), "T2": compare_timeline(case, "T2", t2)}
    want = EXPECTATIONS["timelines"]

    # H1: the recorded original evidence and the standalone script follow T1.
    recorded_ticks = [entry["tick"] for entry in original["log"]]
    script = want["T1"]["ticks"]
    original_ok = (
        recorded_ticks
        == [
            script[s]
            for s in (
                "vague",
                "restated",
                "feedback",
                "approve",
                "dispute",
                "confirm",
                "observed",
                "correct",
                "advance_to_expiry",
                "agreeing",
                "reapprove",
            )
        ]  # fmt: skip
        and compare_history(case, want["T1"]["history"], original["history"]) == []
        and (t1.history, t1.log, t1.queue)
        == (original["history"], original["log"], original["queue"])
    )

    # H2: a repeated feedback value moves no tick; a new value moves exactly one.
    duplicate = (
        t1.ticks["late_feedback"] == t1.ticks["agreeing"]
        and sum(e["action"] == "feedback" for e in t1.log) == 1
    )
    fresh = (
        t2.ticks["late_feedback"] == t2.ticks["agreeing"] + 1
        and sum(e["action"] == "feedback" for e in t2.log) == 2
    )

    # H5: boundary probes, by tag, in both timelines.
    def tagged(timeline: str, observed: Observed) -> list[str]:
        pairs = [
            (p, o)
            for p, o in zip(want[timeline]["probes"], observed.probes, strict=True)
            if {"expiry", "recorded"} & set(p["tags"])
        ]
        return compare_probes(case, [p for p, _ in pairs], [o for _, o in pairs])

    boundaries = {"T1": tagged("T1", t1), "T2": tagged("T2", t2)}

    # H6: controls that a weak or shifted evaluation would pass unnoticed.
    named = [p for p in want["T1"]["probes"] if (p["effective"], p["recorded"]) in NAMED]
    shifted = drive(case, late_rule(case, "approve"), [(e - 1, r) for e, r in NAMED]).probes
    relabelled = [
        {**got, "effective": e, "recorded": r} for got, (e, r) in zip(shifted, NAMED, strict=True)
    ]
    recorded_shift = drive(case, late_rule(case, "approve"), [(e, r - 1) for e, r in NAMED]).probes
    relabelled_recorded = [
        {**got, "effective": e, "recorded": r}
        for got, (e, r) in zip(recorded_shift, NAMED, strict=True)
    ]
    swapped = [
        {**got, "revision": 1} if (got["effective"], got["recorded"]) == (8, 16) else got
        for got in t1.probes
    ]
    controls = {
        "effective_off_by_one_detected": bool(compare_probes(case, named, relabelled)),
        "recorded_off_by_one_detected": bool(compare_probes(case, named, relabelled_recorded)),
        "wrong_revision_same_rule_detected": bool(
            compare_probes(case, want["T1"]["probes"], swapped)
        ),
        "rule_only_comparator_misses_wrong_revision": compare_rules_only(
            case, want["T1"]["probes"], swapped
        )
        == [],
        "t1_expectations_reject_t2": bool(compare_timeline(case, "T1", t2)),
        "t2_expectations_reject_t1": bool(compare_timeline(case, "T2", t1)),
    }

    named_ok = (
        compare_probes(
            case, named, [o for o in t1.probes if (o["effective"], o["recorded"]) in NAMED]
        )
        == []
    )
    checks = {
        "H1": original_ok,
        "H2": duplicate and fresh,
        "H3": mismatches["T1"] == [] and named_ok,
        "H4": mismatches["T2"] == [],
        "H5": boundaries == {"T1": [], "T2": []},
        "H6": all(controls.values()),
    }
    return {
        "checks": checks,
        "controls": controls,
        "mismatches": mismatches,
        "observed": {
            name: {"ticks": o.ticks, "history": o.history, "probes": o.probes}
            for name, o in (("T1", t1), ("T2", t2))
        },
    }


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def pinned_files_match() -> dict[str, bool]:
    manifest = json.loads((HERE / "freeze-1.1.json").read_text())
    return {name: _sha(ROOT / name) == digest for name, digest in manifest["pins"].items()}


def measure() -> dict[str, Any]:
    recorded = json.loads(ORIGINAL.read_text())
    return {
        "protocol": "p04-governed-replay-1.1",
        "targets": {case.name: evaluate(case, recorded["targets"][case.name]) for case in CASES},
    }


def measure_all() -> dict[str, Any]:
    recorded = json.loads(ORIGINAL.read_text())
    first, second = measure(), measure()
    pins = pinned_files_match()
    checks = {c: all(t["checks"][c] for t in first["targets"].values()) for c in CHECKS[:-1]}
    checks["H7"] = json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True) and all(
        pins.values()
    )
    return {
        **first,
        "pins": pins,
        "checks": checks,
        "original": {
            "protocol": recorded["protocol"],
            "checks": recorded["checks"],
            "note": "p04-governed-replay-1 checks, verbatim and separate; G8 stays failed",
        },
    }


def main(argv: list[str]) -> int:
    result = json.loads(json.dumps(measure_all()))
    if "--write" in argv:
        EVIDENCE.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
        print(f"wrote {EVIDENCE.relative_to(ROOT)}")
    elif json.loads(EVIDENCE.read_text()) != result:
        print("evaluation differs from recorded evidence")
        return 1
    print(
        json.dumps(
            {"1.1": result["checks"], "original": result["original"]["checks"]}, sort_keys=True
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
