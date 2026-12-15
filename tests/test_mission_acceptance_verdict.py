"""Offline regression for the #50 harness verdicts and cluster teardown safety.

A run must exit nonzero on any failed or missing criterion, error, unverified cleanup,
tripped bound or shared inventory drift. The Jobs negative control must require a
live writer and an expired lease, fail on a retry and accept only a blocked-then-
present outcome. Teardown phases must all run despite failures and repeated signals,
and a node is adopted only when it is provably the run's own.
"""

import importlib.util
import json
import os
import signal
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]


def load(name: str, relative: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


verdict = load("acceptance_verdict", "scripts/mission_acceptance/verdict.py")
safety = load("v050_safety", "experiments/v050-cluster/safety.py")


def evidence(name: str) -> dict[str, Any]:
    return json.loads((ROOT / "docs/evidence" / name).read_text())


# -- run verdict ---------------------------------------------------------------------------


def passing(ids: tuple[str, ...]) -> list[dict[str, Any]]:
    return [{"id": i, "passed": True} for i in ids]


def test_complete_verified_pass_exits_zero() -> None:
    found = verdict.problems(passing(("a", "b")), ("a", "b"), None, {"cleanup": True})
    assert found == []
    assert verdict.exit_code(found) == 0


@pytest.mark.parametrize(
    ("checks", "error", "conditions", "expected"),
    [
        ([{"id": "a", "passed": False}, {"id": "b", "passed": True}], None, {}, "failed: a"),
        ([{"id": "a", "passed": True}], None, {}, "missing: b"),
        (passing(("a", "b")), "Stop: time limit", {}, "error: Stop: time limit"),
        (passing(("a", "b")), None, {"cleanup": False}, "unverified: cleanup"),
        (
            [{"id": "a", "passed": True}, {"id": "a", "passed": True}, {"id": "b", "passed": True}],
            None,
            {},
            "recorded twice: a",
        ),
        ([{"id": "a", "passed": 1}, {"id": "b", "passed": True}], None, {}, "failed: a"),
    ],
)
def test_any_gap_exits_nonzero_even_without_error(
    checks: list[dict[str, Any]], error: str | None, conditions: dict[str, bool], expected: str
) -> None:
    found = verdict.problems(checks, ("a", "b"), error, conditions)
    assert expected in found
    assert verdict.exit_code(found) == 1


def test_required_sets_match_every_recorded_criterion() -> None:
    for name, required in (
        ("mission-native-baseline.json", verdict.REQUIRED_NATIVE),
        ("mission-local-combined.json", verdict.REQUIRED_LOCAL),
        ("mission-cluster.json", verdict.REQUIRED_CLUSTER),
    ):
        assert [c["id"] for c in evidence(name)["checks"]] == list(required), name


def test_original_evidence_keeps_its_failures_under_the_new_verdict() -> None:
    cluster = evidence("mission-cluster.json")
    found = verdict.problems(
        cluster["checks"],
        verdict.REQUIRED_CLUSTER,
        cluster["error"],
        verdict.cluster_conditions(cluster, {}),
    )
    assert "failed: jobs_no_intent_duplicate_control" in found
    native = evidence("mission-native-baseline.json")
    found = verdict.problems(native["checks"], verdict.REQUIRED_NATIVE, native["error"], {})
    assert found == ["failed: product_restricted_operator"]


def cluster_report(**changes: Any) -> dict[str, Any]:
    unchanged = {"unchanged": True}
    report: dict[str, Any] = {
        "teardown": {"cluster": "removed", "network": "removed", "private_directory": "removed"},
        "platform_teardown": {"ports_closed": True, "private_directory_removed": True},
        "guard": {"stopped": None},
        "inventory": {
            "kind_clusters": [1, 1],
            "containers": unchanged,
            "networks": unchanged,
            "images": unchanged,
        },
        "driver_errors": [],
    }
    report.update(changes)
    return report


def test_cluster_conditions_hold_for_a_clean_run() -> None:
    assert all(verdict.cluster_conditions(cluster_report(), {}).values())


@pytest.mark.parametrize(
    ("changes", "failures", "condition"),
    [
        ({"guard": {"stopped": "guest growth reached the bound"}}, {}, "bounds_held"),
        ({"guard": {}}, {}, "bounds_held"),
        (
            {
                "inventory": {
                    "kind_clusters": [1, 1],
                    "containers": {"unchanged": True},
                    "networks": {"unchanged": True},
                    "images": {"unchanged": False},
                }
            },
            {},
            "shared_inventory_unchanged",
        ),
        ({"inventory": {"kind_clusters": [1, 2]}}, {}, "shared_inventory_unchanged"),
        ({"inventory": None}, {}, "shared_inventory_unchanged"),
        (
            {"teardown": {"cluster": "remains", "network": "removed", "private_directory": "x"}},
            {},
            "cluster_removed",
        ),
        (
            {
                "teardown": {
                    "cluster": "removed",
                    "network": "removed",
                    "private_directory": "removed",
                    "error": "OwnershipError",
                }
            },  # noqa: E501
            {},
            "cluster_removed",
        ),
        (
            {"teardown": {"network": "removed", "private_directory": "removed"}},
            {},
            "cluster_removed",
        ),
        ({"platform_teardown": None}, {}, "platform_cleaned"),
        ({"driver_errors": ["boom"]}, {}, "driver_clean"),
        ({}, {"teardown": "KeyboardInterrupt: signal 15"}, "teardown_phases_completed"),
    ],
)
def test_cluster_conditions_fail_closed(
    changes: dict[str, Any], failures: dict[str, str], condition: str
) -> None:
    held = verdict.cluster_conditions(cluster_report(**changes), failures)
    assert held[condition] is False
    found = verdict.problems(passing(("a",)), ("a",), None, held)
    assert f"unverified: {condition}" in found


# -- Jobs negative control -----------------------------------------------------------------


HOLD = "11111111-2222-4333-8444-555555555555"


def holds(status: str, reservation_id: str = HOLD) -> list[dict[str, str]]:
    return [{"reservation_id": reservation_id, "status": status}]


def safe_control(**changes: Any) -> dict[str, Any]:
    observed: dict[str, Any] = {
        "writer_paused_before_submit": True,
        "writer_running_at_reconcile": True,
        "lease": {
            "claimed_status": "claimed",
            "claimed_generation": 1,
            "claimed_lease_expires_at": "2026-12-15T21:00:40Z",
            "reconciled_after_expiry": True,
            "expired_status": "uncertain",
            "expired_reason": "lease_expired_after_send",
            "expired_generation": 1,
        },
        "submission_path": "external",
        "work_reservations_before_reconcile": holds("active"),
        "first_reconcile": {"result": "absent", "proof": "none", "decision": "blocked"},
        "before_resume": {
            "mission_state": "blocked",
            "generations": [1],
            "jobs": 1,
            "submissions": 0,
            "effects": 0,
            "work_reservations": holds("active"),
        },
        "after_resume": {
            "reconcile": {"result": "present", "proof": None, "decision": "completed"},
            "mission_state": "completed",
            "submissions": 1,
            "effects": 1,
            "effect_generations": [1],
            "work_reservations": holds("released"),
        },
    }
    observed.update(changes)
    return observed


def test_blocked_then_present_passes() -> None:
    assert verdict.no_intent_control(safe_control()) == (True, [])


def test_the_observed_duplicate_fails() -> None:
    observed = {
        "writer_paused_before_submit": True,
        "writer_running_at_reconcile": True,
        "lease_expired": True,
        "first_reconcile": {"result": "absent", "proof": "no_intent", "decision": "retry"},
        "after_resume": {"submissions": 2, "effects": 2, "effect_generations": [1, 2]},
    }
    passed, reasons = verdict.no_intent_control(observed)
    assert any("lease expiry not demonstrated" in r for r in reasons)
    observed = safe_control(
        first_reconcile={"result": "absent", "proof": "no_intent", "decision": "retry"},
        after_resume={"submissions": 2, "effects": 2, "effect_generations": [1, 2]},
    )
    passed, reasons = verdict.no_intent_control(observed)
    assert not passed
    assert any("#73" in r for r in reasons)


def test_a_retry_fails_even_when_the_target_shows_one_effect() -> None:
    observed = safe_control(
        first_reconcile={"result": "absent", "proof": "no_intent", "decision": "retry"}
    )
    assert verdict.no_intent_control(observed)[0] is False


@pytest.mark.parametrize("missing", ["writer_paused_before_submit", "writer_running_at_reconcile"])
def test_the_control_counts_only_with_a_live_writer_and_an_expired_lease(missing: str) -> None:
    passed, reasons = verdict.no_intent_control(safe_control(**{missing: False}))
    assert not passed and reasons


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("mission_state", "completed"),
        ("generations", [1, 2]),
        ("generations", [2]),
        ("jobs", 2),
        ("submissions", 1),
        ("effects", 1),
        ("work_reservations", holds("released")),
        ("work_reservations", holds("active", "99999999-2222-4333-8444-555555555555")),
        ("work_reservations", []),
    ],
)
def test_blocked_work_must_stay_untouched_until_the_writer_returns(
    field: str, value: object
) -> None:
    observed = safe_control()
    observed["before_resume"] = {**observed["before_resume"], field: value}
    assert verdict.no_intent_control(observed)[0] is False


def test_a_missing_observation_before_resume_fails() -> None:
    observed = safe_control()
    del observed["before_resume"]
    assert verdict.no_intent_control(observed)[0] is False


@pytest.mark.parametrize(
    "after",
    [
        {"submissions": 2, "effects": 1},
        {"submissions": 1, "effects": 0},
        {"reconcile": {"result": "absent", "decision": "blocked"}},
        {"mission_state": "blocked"},
        {"effect_generations": [2]},
        {"effect_generations": []},
        {"work_reservations": holds("active")},
        {"work_reservations": holds("released", "99999999-2222-4333-8444-555555555555")},
        {"work_reservations": None},
    ],
)
def test_the_returned_writer_must_settle_once(after: dict[str, Any]) -> None:
    observed = safe_control()
    observed["after_resume"] = {**observed["after_resume"], **after}
    assert verdict.no_intent_control(observed)[0] is False


# -- teardown safety -----------------------------------------------------------------------


def test_every_phase_runs_despite_failures_and_interrupts() -> None:
    ran: list[str] = []

    def phase(name: str, failure: BaseException | None = None) -> Any:
        def call() -> str:
            ran.append(name)
            if failure is not None:
                raise failure
            return name

        return call

    report: dict[str, Any] = {}
    failures = safety.run_phases(
        [
            ("node_adoption", phase("node_adoption", RuntimeError("inspect failed"))),
            ("driver", phase("driver", KeyboardInterrupt("signal 2"))),
            ("platform", phase("platform", SystemExit(3))),
            ("teardown", phase("teardown")),
            ("guard", phase("guard")),
        ],
        report,
    )
    assert ran == ["node_adoption", "driver", "platform", "teardown", "guard"]
    assert set(failures) == {"node_adoption", "driver", "platform"}
    assert report == {"teardown": "teardown", "guard": "guard"}


def test_repeated_signals_during_teardown_are_recorded_not_raised() -> None:
    received: list[int] = []
    before = signal.getsignal(signal.SIGTERM)
    with safety.deferred_signals(received):
        os.kill(os.getpid(), signal.SIGTERM)
        os.kill(os.getpid(), signal.SIGINT)
        os.kill(os.getpid(), signal.SIGTERM)
    assert received == [signal.SIGTERM, signal.SIGINT, signal.SIGTERM]
    assert signal.getsignal(signal.SIGTERM) == before


NAME, NETWORK = "passish-v003-abcd1234", "f" * 64


def node(label: str = NAME, networks: dict[str, Any] | None = None) -> dict[str, Any]:
    attached = {NAME: {"NetworkID": NETWORK}} if networks is None else networks
    return {
        "Config": {"Labels": {"io.x-k8s.kind.cluster": label}},
        "NetworkSettings": {"Networks": attached},
    }


def test_only_the_runs_own_node_is_adopted() -> None:
    assert safety.adoptable(node(), NAME, NETWORK) is True
    assert safety.adoptable(node(label="other"), NAME, NETWORK) is False
    assert safety.adoptable(node(), NAME, None) is False
    extra = {NAME: {"NetworkID": NETWORK}, "podman": {"NetworkID": "e" * 64}}
    assert safety.adoptable(node(networks=extra), NAME, NETWORK) is False
    # A network of the same name recreated by someone else: a replacement.
    replaced = {NAME: {"NetworkID": "0" * 64}}
    assert safety.adoptable(node(networks=replaced), NAME, NETWORK) is False
    assert safety.adoptable({}, NAME, NETWORK) is False


def test_the_control_requires_the_external_submission_path() -> None:
    passed, reasons = verdict.no_intent_control(safe_control(submission_path="guarded"))
    assert not passed
    assert any("external" in r for r in reasons)
    assert verdict.no_intent_control(safe_control(submission_path="external"))[0] is True


@pytest.mark.parametrize("value", [None, "guarded", ""])
def test_a_missing_or_wrong_submission_path_fails(value: str | None) -> None:
    observed = safe_control()
    if value is None:
        del observed["submission_path"]
    else:
        observed["submission_path"] = value
    passed, reasons = verdict.no_intent_control(observed)
    assert not passed
    assert any("submission path" in r for r in reasons)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("claimed_status", "eligible"),
        ("claimed_generation", 2),
        ("claimed_lease_expires_at", None),
        ("reconciled_after_expiry", False),
        ("expired_status", "claimed"),
        ("expired_reason", "stop_requested"),
        ("expired_generation", 2),
    ],
)
def test_lease_expiry_needs_direct_evidence(field: str, value: object) -> None:
    observed = safe_control()
    observed["lease"] = {**observed["lease"], field: value}
    passed, reasons = verdict.no_intent_control(observed)
    assert not passed
    assert any("lease expiry not demonstrated" in r for r in reasons)


@pytest.mark.parametrize("lease", [None, {}])
def test_missing_lease_evidence_fails(lease: dict[str, Any] | None) -> None:
    observed = safe_control(lease=lease)
    assert verdict.no_intent_control(observed)[0] is False


def test_unknown_effect_alone_is_not_lease_evidence() -> None:
    observed = safe_control(lease_expired=True)
    del observed["lease"]
    assert verdict.no_intent_control(observed)[0] is False


@pytest.mark.parametrize(
    "reservations",
    [
        None,
        [],
        holds("released"),
        holds("active") + holds("active", "99999999-2222-4333-8444-555555555555"),
    ],
)
def test_one_active_work_reservation_is_required_at_reconcile(reservations: object) -> None:
    observed = safe_control(work_reservations_before_reconcile=reservations)
    assert verdict.no_intent_control(observed)[0] is False
