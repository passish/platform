"""Offline checks of the #84 V005 reference correlation and allowlist (standard library only).

The OpenTelemetry side runs in its own locked environment: experiments/p03-observability.
"""

import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
PATH = ROOT / "experiments/p03-observability/correlation.py"


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("p03_correlation", PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Dataclasses resolve their module through sys.modules while the class is created.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


c = load()


def observed_from(nodes: dict[tuple[str, int], Any]) -> list[Any]:
    return [
        c.Observed(n.run_id, n.step, n.attempt, str(n.kind), n.parent_step, False, str(n.outcome))
        for n in nodes.values()
    ]


@pytest.mark.parametrize("case", list(c.Case))
@pytest.mark.parametrize("product", list(c.Product))
def test_scripts_follow_the_envelope_contract(case, product) -> None:
    starts = [i.envelope for i in c.script(case, product) if isinstance(i, c.Start)]
    assert [e.step for e in starts] == list(range(1, len(starts) + 1))
    assert len({e.run_id for e in starts}) == 1
    assert all(e.schema_version == c.SCHEMA_VERSION and e.product is product for e in starts)
    assert starts[0].kind is c.Kind.MISSION and starts[0].parent_step is None
    assert repr(c.script(case, product)) == repr(c.script(case, product)), "deterministic"


def test_reference_records_lost_steps_from_the_write_ahead_start() -> None:
    nodes = c.reference(c.script(c.Case.LOST_SPAN, c.Product.BOOKING))
    lost = sorted(f"a{n.attempt}:{n.tool or n.kind}" for n in nodes.values() if n.outcome == "lost")
    assert lost == ["a1:attempt", "a1:submit"]
    assert {n.tool for n in nodes.values() if n.attempt == 2} == {None, c.Tool.RECONCILE}


def test_timeout_blocks_the_mission_without_a_second_attempt() -> None:
    nodes = c.reference(c.script(c.Case.TIMEOUT, c.Product.SHOP)).values()
    assert {n.attempt for n in nodes} == {0, 1}
    assert next(n for n in nodes if n.kind == "mission").outcome == "blocked"


def test_complete_observation_matches_the_reference() -> None:
    nodes = c.reference(c.script(c.Case.RETRY, c.Product.SHOP))
    result = c.compare(nodes, observed_from(nodes))
    assert result.matched == result.expected == 9
    assert (result.attempts_reconstructed, result.attempts_expected) == (2, 2)
    assert not (result.missing or result.orphans or result.parent_mismatch)


def test_gaps_orphans_and_foreign_spans_are_reported_not_repaired() -> None:
    nodes = c.reference(c.script(c.Case.SUCCESS, c.Product.SHOP))
    seen = [o for o in observed_from(nodes) if o.kind != "attempt"]
    seen = [
        c.Observed(o.run_id, o.step, o.attempt, o.kind, None, True, o.outcome)
        if o.attempt == 1
        else o
        for o in seen
    ]
    seen += [
        c.Observed("run_000000000000", 1, 0, "mission", None, False, "ok"),
        c.Observed(None, None, None, None, None, False, None),
    ]
    result = c.compare(nodes, seen)
    assert result.missing == ["a1:attempt"]
    assert sorted(result.orphans) == [
        "a1:evidence",
        "a1:tool/browse",
        "a1:tool/infer",
        "a1:tool/submit",
    ]
    assert (result.invented, result.uncorrelatable) == (1, 1)
    assert result.attempts_reconstructed == 0


def test_wrong_parent_and_outcome_are_mismatches() -> None:
    nodes = c.reference(c.script(c.Case.SUCCESS, c.Product.SHOP))
    seen = observed_from(nodes)
    seen[2] = c.Observed(seen[2].run_id, seen[2].step, 1, "tool", 1, False, "error")
    result = c.compare(nodes, seen)
    assert result.parent_mismatch == result.outcome_mismatch == ["a1:tool/browse"]


def test_allowlist_drops_payloads_and_marker_bearing_values() -> None:
    rejections = c.Rejections()
    clean = c.sanitize(
        {
            "passish.run_id": "run_0123456789ab",
            "passish.tool": "browse",
            "passish.payload.auth": "Bearer " + c.MARKERS["credential"],
            "passish.operation_id": "op_" + c.MARKERS["target_payload"],
            "passish.kind": "tool " + c.MARKERS["prompt"],
            "passish.attempt": True,
            "passish.step": 99999,
            "exception.message": c.MARKERS["tenant_payload"],
        },
        rejections,
    )
    assert clean == {"passish.run_id": "run_0123456789ab", "passish.tool": "browse"}
    assert (rejections.unknown_key, rejections.invalid_value) == (2, 4)
    assert not any(c.scan([str(clean), repr(rejections)]).values())


def test_marker_in_a_key_is_rejected_and_not_retained() -> None:
    rejections = c.Rejections()
    key = "passish." + c.MARKERS["credential"]
    assert c.sanitize({key: "x", "passish.payload." + c.MARKERS["prompt"]: 1}, rejections) == {}
    assert rejections.unknown_key == 2
    assert not any(c.scan([repr(rejections), str(vars(rejections))]).values())
    with pytest.raises(c.CardinalityError) as error:
        c.metric_labels({key: "shop"})
    assert error.value.reason is c.Reason.UNKNOWN_LABEL
    assert not any(c.scan([str(error.value), repr(error.value.args)]).values())


def test_invalid_label_value_raises_a_fixed_reason_without_the_value() -> None:
    with pytest.raises(c.CardinalityError) as error:
        c.metric_labels({"passish.outcome": "ok " + c.MARKERS["tenant_payload"]})
    assert error.value.reason is c.Reason.LABEL_VALUE
    assert str(error.value) == "label_value"


def test_high_cardinality_labels_are_refused_with_one_message() -> None:
    messages = set()
    for seq in range(500):
        for label in ({"passish.run_id": c.opaque("run", seq)}, {"passish.step": str(seq)}):
            with pytest.raises(c.CardinalityError) as error:
                c.metric_labels(label)
            messages.add(str(error.value))
    assert messages == {"unknown_label"}


@pytest.mark.parametrize(
    "labels",
    [
        {"passish.run_id": "run_0123456789ab"},
        {"passish.product": "shop", "tenant": "t1"},
        {"passish.outcome": "unknown"},
        {"passish.kind": 3},
    ],
)
def test_metric_labels_reject_unbounded_keys_and_values(labels) -> None:
    with pytest.raises(c.CardinalityError):
        c.metric_labels(labels)


def test_metric_label_bound_is_the_product_of_closed_sets() -> None:
    combos = {
        tuple(
            c.metric_labels({"passish.product": p, "passish.kind": k, "passish.outcome": o}).items()
        )
        for p in c.Product
        for k in c.Kind
        for o in c.Outcome
    }
    assert len(combos) == c.MAX_METRIC_SERIES == 40


def test_reference_log_records_carry_no_payload() -> None:
    log = c.ReferenceLog()
    instructions = c.script(c.Case.RETRY, c.Product.SHOP)
    log.apply(instructions, instructions[0].envelope.run_id)
    assert len(log.records) == 18
    assert not any(c.scan(log.records).values())


def test_scan_counts_each_marker_class() -> None:
    text = c.MARKERS["credential"] * 2 + c.MARKERS["prompt"]
    assert c.scan([text, "clean"]) == {
        "credential": 2,
        "prompt": 1,
        "tenant_payload": 0,
        "target_payload": 0,
        "operator_environment": 0,
    }
