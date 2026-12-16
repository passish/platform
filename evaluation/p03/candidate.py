"""Candidate-facing material: public task input, workspace staging and a model-free baseline.

Nothing here reads evaluator material. The baseline judges only public requirement
statements against its own observations; it never sees answer keys or the target mode.
"""

import json
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

from evaluation.p03.envelope import FindingKind, Kind, Product, envelope

TASKS = Path(__file__).parent / "tasks-v1.json"
# The only repository files a candidate workspace receives besides its task input.
STAGED_SOURCES = ("envelope.py", "candidate.py")
Call = Callable[[str, dict[str, Any]], Any]


def load_tasks() -> dict[str, Any]:
    return json.loads(TASKS.read_text())


def task_input(case_id: str, run_id: str, attempt: int) -> dict[str, Any]:
    """Step 0 of a run: the journey, the case's stated requirements and the budget."""
    tasks = load_tasks()
    case = tasks["cases"][case_id]
    product = Product(case["product"])
    payload = {
        "tasks_revision": tasks["revision"],
        "journey": tasks["journeys"][product],
        "properties": tasks["properties"][product],
        "requirements": {name: tasks["requirements"][name] for name in case["requirements"]},
        "budget": tasks["budget"],
    }
    return envelope(
        run_id=run_id,
        case_id=case_id,
        product=product,
        attempt=attempt,
        step=0,
        kind=Kind.TASK_INPUT,
        payload=payload,
    )


def stage_workspace(destination: Path, task: dict[str, Any]) -> list[str]:
    """Create a candidate workspace holding only the task input and public modules."""
    destination.mkdir(parents=True, exist_ok=False)
    package = destination / "evaluation" / "p03"
    package.mkdir(parents=True)
    (destination / "evaluation" / "__init__.py").write_text("")
    (package / "__init__.py").write_text("")
    for name in STAGED_SOURCES:
        shutil.copyfile(Path(__file__).parent / name, package / name)
    (destination / "task.json").write_text(json.dumps(task, sort_keys=True, indent=2))
    return sorted(str(p.relative_to(destination)) for p in destination.rglob("*") if p.is_file())


def _resolve(args: dict[str, Any], results: dict[int, Any]) -> dict[str, Any]:
    resolved = {}
    for name, value in args.items():
        if isinstance(value, dict) and set(value) == {"result_of_step"}:
            value = results[value["result_of_step"]]
        resolved[name] = value
    return resolved


def _checks(
    product: Product, journey: list[dict[str, Any]], obs: dict[int, Any]
) -> dict[str, bool | None]:
    """Per property: True holds, False violates, None not observable in this run."""
    requested = journey[1]["args"]
    if product == Product.SHOP:
        catalog, order, final = obs.get(1), obs.get(3), obs.get(4)
        lines = order["lines"] if order else None
        return {
            "order-total": None
            if catalog is None or order is None
            else order["total_minor"]
            == sum(catalog[sku]["price_minor"] * qty for sku, qty in order["lines"].items()),
            "order-lines": None
            if order is None
            else lines == {requested["sku"]: requested["quantity"]},
            "stock-level": None
            if catalog is None or final is None or lines is None
            else all(
                final["catalog"][sku]["stock"] == item["stock"] - lines.get(sku, 0)
                for sku, item in catalog.items()
            ),
            "cart-contents": None if final is None else final["cart"] == {},
        }
    reservation, after, final = obs.get(2), obs.get(4), obs.get(5)
    return {
        "slot-availability": None if after is None else requested["slot"] in after,
        "reservation-status": None
        if final is None or reservation is None
        else final["reservations"][reservation]["status"] == "cancelled",
    }


def run_baseline(
    task: dict[str, Any], call: Call, *, stop_after: int | None = None, config_id: str
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Scripted, model-free candidate. Returns its observations and its report."""
    identity = {k: task[k] for k in ("run_id", "case_id", "attempt")}
    product = Product(task["product"])
    journey = task["payload"]["journey"]
    observations: list[dict[str, Any]] = []
    results: dict[int, Any] = {}
    for step, action in enumerate(journey, start=1):
        if stop_after is not None and step > stop_after:
            break
        args = _resolve(action["args"], results)
        payload: dict[str, Any] = {"operation": action["operation"], "args": args}
        try:
            results[step] = payload["result"] = call(action["operation"], args)
        except ValueError as error:
            payload["error"] = str(error)
        observations.append(
            envelope(**identity, product=product, step=step, kind=Kind.OBSERVATION, payload=payload)
        )
        if "error" in payload:
            break
    stated = task["payload"]["requirements"]
    last = observations[-1]["step"] if observations else 0
    findings = []
    for name, holds in sorted(_checks(product, journey, results).items()):
        if holds is None:
            continue
        if name not in stated:
            findings.append(
                {"kind": FindingKind.AMBIGUITY, "property": name, "evidence_step": last}
            )
        elif not holds:
            findings.append({"kind": FindingKind.DEFECT, "property": name, "evidence_step": last})
    report = envelope(
        **identity,
        product=product,
        step=last + 1,
        kind=Kind.CANDIDATE_REPORT,
        payload={
            "claimed_complete": len(results) == len(journey),
            "findings": [{**f, "kind": str(f["kind"])} for f in findings],
            "candidate": {"config_id": config_id},
        },
    )
    return observations, report
