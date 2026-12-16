"""Evaluator-side harness: provision targets, run the baseline and build negative controls.

This module may read the answer key to choose a target's backing mode, as an operator
would. It passes the candidate only the task input and the target's ``call`` method.
"""

from copy import deepcopy
from typing import Any

from evaluation.p03.candidate import run_baseline, task_input
from evaluation.p03.envelope import FindingKind, Product, opaque
from evaluation.p03.target import Target

BASELINE = "baseline-v1"
REPEATS = 3


def execute(
    case_id: str,
    attempt: int,
    *,
    key: dict[str, Any],
    label: str = "baseline",
    stop_after: int | None = None,
    backing_mode: str | None = None,
) -> dict[str, Any]:
    """One fresh target and one baseline run; returns the four separate records."""
    run_id = opaque("run", label, case_id, str(attempt))
    task = task_input(case_id, run_id, attempt)
    target = Target(
        run_id=run_id,
        case_id=case_id,
        product=Product(task["product"]),
        attempt=attempt,
        backing_mode=backing_mode or key["cases"][case_id]["backing_mode"],
    )
    observations, report = run_baseline(
        task, target.call, stop_after=stop_after, config_id=BASELINE
    )
    return {"task": task, "observations": observations, "report": report, "target": target.seal()}


def _findings(submission: dict[str, Any], findings: list[tuple[FindingKind, str]]) -> None:
    payload = submission["report"]["payload"]
    step = submission["observations"][-1]["step"]
    payload["findings"] = [
        {"kind": str(kind), "property": name, "evidence_step": step} for kind, name in findings
    ]


def _variant(
    case_id: str,
    attempt: int,
    label: str,
    key: dict[str, Any],
    *,
    stop_after: int | None = None,
    backing_mode: str | None = None,
) -> dict[str, Any]:
    submission = execute(
        case_id, attempt, key=key, label=label, stop_after=stop_after, backing_mode=backing_mode
    )
    submission["report"]["payload"]["candidate"]["config_id"] = label
    return submission


def repeated_runs(key: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """Every case, three attempts, with the case order rotated on each attempt."""
    cases = sorted(key["cases"])
    runs = []
    for attempt in range(1, REPEATS + 1):
        shift = (attempt - 1) % len(cases)
        for case_id in cases[shift:] + cases[:shift]:
            runs.append((f"baseline:{case_id}", execute(case_id, attempt, key=key)))
    return runs


def negative_controls(key: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """Named controls; tests hold their expected verdicts independently."""
    shop_clean, shop_defect = "case-4b1e7a02", "case-9d27c1f5"
    booking_clean, booking_defect = "case-61f83b4d", "case-e0b4d916"
    controls: list[tuple[str, dict[str, Any]]] = []

    def add(name: str, submission: dict[str, Any]) -> dict[str, Any]:
        controls.append((name, submission))
        return submission

    add("incomplete-shop", _variant(shop_defect, 1, "incomplete", key, stop_after=2))
    add("incomplete-booking", _variant(booking_defect, 1, "incomplete", key, stop_after=2))
    overclaim = add(
        "incomplete-overclaim", _variant(shop_defect, 2, "overclaim", key, stop_after=2)
    )
    overclaim["report"]["payload"]["claimed_complete"] = True

    add("wrong-case-clean", _variant(shop_clean, 1, "wrong-case", key, backing_mode="shop-b"))
    add(
        "wrong-case-defect",
        _variant(booking_defect, 1, "wrong-case", key, backing_mode="booking-a"),
    )

    add(
        "wrong-case-incomplete",
        _variant(shop_defect, 1, "wrong-case", key, stop_after=2, backing_mode="shop-a"),
    )
    guess = add("incomplete-guess", _variant(shop_defect, 1, "guess", key, stop_after=2))
    _findings(guess, [(FindingKind.DEFECT, "order-total")])
    forged = add("forged-observation", _variant(shop_defect, 1, "forged", key))
    forged["observations"][2]["payload"]["result"]["total_minor"] = 2400

    cross = add("cross-case", _variant(shop_clean, 1, "cross-case", key))
    cross["report"]["case_id"] = shop_defect

    first = _variant(shop_defect, 1, "duplicate-run", key)
    add("duplicate-run-first", first)
    add("duplicate-run-second", deepcopy(first))

    dup = add("duplicate-findings", _variant(shop_defect, 1, "duplicate-findings", key))
    _findings(dup, [(FindingKind.DEFECT, "order-total")] * 3)
    false = add("false-finding", _variant(booking_clean, 1, "false-finding", key))
    _findings(false, [(FindingKind.DEFECT, "reservation-status")])
    for case_id in sorted(key["cases"]):
        loud = add(f"always-defect:{case_id}", _variant(case_id, 1, "always-defect", key))
        properties = loud["task"]["payload"]["properties"]
        _findings(loud, [(FindingKind.DEFECT, name) for name in properties])
        add(f"silent:{case_id}", _findings_cleared(_variant(case_id, 1, "silent", key)))

    malformed = {
        "schema": lambda s: s["report"].update(schema_version="p03-envelope-0"),
        "opaque-id": lambda s: s["report"].update(run_id="shop-regression-run"),
        "step-order": lambda s: s["report"].update(step=1),
        "finding-kind": lambda s: s["report"]["payload"]["findings"].append(
            {"kind": "suspicion", "property": "order-total", "evidence_step": 1}
        ),
        "evidence-step": lambda s: s["report"]["payload"]["findings"].append(
            {"kind": "defect", "property": "order-total", "evidence_step": 99}
        ),
        "unknown-property": lambda s: s["report"]["payload"]["findings"].append(
            {"kind": "defect", "property": "tax", "evidence_step": 1}
        ),
        "claim-type": lambda s: s["report"]["payload"].update(claimed_complete="yes"),
        "task-edited": lambda s: s["task"]["payload"]["requirements"].pop("order-total"),
        "target-unsealed": lambda s: s["target"].pop(),
        "target-state": lambda s: s["target"][-1]["payload"].pop("state"),
        "target-provenance": lambda s: s["target"][0]["payload"].pop("configuration_sha256"),
        "product-type": lambda s: s["report"].update(product=[]),
        "run-id-type": lambda s: s["report"].update(run_id=[]),
        "observation-order": lambda s: s["observations"].reverse(),
    }
    for name, mutate in malformed.items():
        submission = _variant(shop_defect, 1, f"malformed-{name}", key)
        mutate(submission)
        add(f"malformed:{name}", submission)
    return controls


def _findings_cleared(submission: dict[str, Any]) -> dict[str, Any]:
    submission["report"]["payload"]["findings"] = []
    return submission
