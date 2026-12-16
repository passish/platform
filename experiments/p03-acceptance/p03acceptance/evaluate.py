"""Acceptance evaluator mapping around the frozen bridge. Evaluator process only.

Additive by construction: ``bridge.py`` and ``scoring.py`` are loaded unchanged and
checked against the freeze manifest before use. The mapping supplies what bridge-1
hard-codes for the calibration fixture:

- ``KEY_PATH`` and ``main`` read the public calibration key and a products x variants
  plan. Here each run is scored with ``score_run`` and a single-case key view built from
  the private case set (``cases.key_view``), whose digest must equal the committed one.
- bridge-1 keys ``requested`` by product. A view holds one case, so each case has its own
  requested lines or slot and its own ambiguity alternatives.
- bridge-1 applies ambiguity alternatives and ``mutations_under_ambiguity`` only when the
  variant label is ``ambiguous``. The view's label is the case category, and only
  ambiguity cases are labelled ``ambiguous``.
- Accounting by category and paired A/B listing are added around #90 ``account``. They
  never change a verdict.
- ``reconciliation_audit`` aligns runner mutations with target effects per operation.
"""

import hashlib
import json
import sys
from collections import defaultdict
from pathlib import Path
from types import ModuleType
from typing import Any

from . import cases
from .fixtures import REPO, adapter

BRIDGE = REPO / "experiments/p03-agent/evaluator/bridge.py"
SCORING = REPO / "evaluation/p03/evaluator/scoring.py"
CORRELATION = REPO / "experiments/p03-observability/correlation.py"
COMPARED = ("pydantic-ai-a", "pydantic-ai-b")
PAIR_FIELDS = ("status", "claimed_complete", "claim_mismatch", "findings", "counts")


class FreezeError(Exception):
    """A frozen input differs from the manifest; nothing is scored."""


def load_frozen(path: Path, name: str, manifest: dict[str, Any]) -> ModuleType:
    data = path.read_bytes()
    entry = manifest["files"].get(path.relative_to(REPO).as_posix())
    if entry is None or hashlib.sha256(data).hexdigest() != entry["sha256"]:
        raise FreezeError(f"drift:{path.relative_to(REPO).as_posix()}")
    # Execute exactly the bytes that were hashed: no second read, no bytecode cache.
    code = compile(data, str(path), "exec", dont_inherit=True)
    module = ModuleType(name)
    module.__file__ = str(path)
    sys.modules[name] = module  # dataclasses and enums resolve their module here.
    try:
        exec(code, module.__dict__)  # noqa: S102
    except BaseException:
        sys.modules.pop(name, None)
        raise
    return module


def check_case_set(doc: dict[str, Any], committed_sha256: str, manifest: dict[str, Any]) -> None:
    if cases.digest(doc) != committed_sha256:
        raise FreezeError("case_set_digest")
    if doc.get("frozen_manifest_sha256") != manifest["manifest_sha256"]:
        raise FreezeError("case_set_manifest")
    problems = cases.schema_problems(doc)
    if problems:
        raise FreezeError("case_set_schema:" + ",".join(problems))


def score(
    bridge: ModuleType,
    doc: dict[str, Any],
    case: dict[str, Any],
    case_id: str,
    host: dict[str, Any],
    target: dict[str, Any] | None,
) -> dict[str, Any]:
    view = cases.key_view(doc, case)
    verdict = bridge.score_run(host, target, cases.bridge_entry(case_id, case), view)
    verdict["category"] = case["category"]
    verdict["case_set_sha256"] = cases.digest(doc)
    if target is not None and verdict.get("status") != "rejected":
        verdict["reconciliation_audit"] = reconciliation_audit(host, target)
    return verdict


def accounting(scoring: ModuleType, verdicts: list[dict[str, Any]]) -> dict[str, Any]:
    by_config: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_category: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for verdict in verdicts:
        config = str(verdict.get("configuration"))
        by_config[config].append(verdict)
        by_category[f"{config}/{verdict.get('product')}/{verdict.get('category')}"].append(verdict)
    return {
        "per_configuration": {k: scoring.account(v) for k, v in sorted(by_config.items())},
        "per_category": {k: scoring.account(v) for k, v in sorted(by_category.items())},
        "paired": paired(verdicts),
    }


def paired(verdicts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A and B on the same case and attempt: which fields agree. Never a score."""
    cells: dict[tuple[str, int], dict[str, dict[str, Any]]] = defaultdict(dict)
    for verdict in verdicts:
        if verdict.get("configuration") in COMPARED:
            cells[(verdict["case_id"], verdict["attempt"])][verdict["configuration"]] = verdict
    out = []
    for (case_id, attempt), pair in sorted(cells.items()):
        a, b = (pair.get(c) for c in COMPARED)
        row: dict[str, Any] = {"case_id": case_id, "attempt": attempt}
        if a is None or b is None or "rejected" in (a.get("status"), b.get("status")):
            row["comparable"] = False
        else:
            row["comparable"] = True
            row["differs"] = sorted(f for f in PAIR_FIELDS if a.get(f) != b.get(f))
        out.append(row)
    return out


def reconciliation_audit(host: dict[str, Any], target: dict[str, Any]) -> dict[str, Any]:
    """Operation-level alignment of runner mutations with the target's effect records.

    The targets record no operation ID, so alignment is by order and kind. That is sound
    only because one actor acts at a time in one case. ``ok`` expects one effect;
    ``rejected``, ``ambiguous`` and ``cancelled`` expect none (adapter-1 refuses before
    the click); ``unacknowledged`` expects what the runner's reconcile reported.
    """
    statuses = {e["step"]: e["payload"] for e in host["runner_input"] if e["kind"] == "observation"}
    actions = [e for e in host["runner_output"] if e["kind"] == "action"]
    answers = {
        a["payload"]["args"].get("operation_id"): statuses.get(a["step"], {})
        .get("facts", {})
        .get("effect")
        for a in actions
        if a["payload"]["action"] == "reconcile"
    }
    effects = [e for e in target["events"] if e.get("kind") in adapter.EFFECT_KIND.values()]
    queue = list(effects)
    operations, anomalies = [], []
    for a in sorted(actions, key=lambda e: e["step"]):
        payload = a["payload"]
        if payload["effect"] != "mutation" or payload["action"] == "reconcile":
            continue
        status = statuses.get(a["step"], {}).get("status")
        kind = adapter.EFFECT_KIND[payload["action"]]
        if status == "ok":
            want: int | None = 1
        elif status == "unacknowledged":
            want = {"committed": 1, "absent": 0}.get(answers.get(payload["operation_id"]))
        else:
            want = 0
        taken = 0
        while queue and queue[0]["kind"] == kind and (want is None or taken < want):
            queue.pop(0)
            taken += 1
        if want is not None and taken != want:
            anomalies.append(f"{payload['operation_id']}:expected_{want}_found_{taken}")
        operations.append(
            {
                "operation_id": payload["operation_id"],
                "action": payload["action"],
                "status": status,
                "expected_effects": want,
                "aligned_effects": taken,
            }
        )
    anomalies += [f"unattributed:{e['kind']}" for e in queue]
    return {"operations": operations, "anomalies": anomalies, "basis": "order_and_kind"}


def load_json(path: Path) -> Any:  # noqa: ANN401
    return json.loads(path.read_text())
