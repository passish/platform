"""BC11 lease rules without infrastructure (#49)."""

from datetime import UTC, datetime, timedelta

import pytest
from passish_api.application.environment import decode_lease, encode_lease
from passish_api.domain.environment import (
    EnvironmentLease,
    EnvironmentRejected,
    EnvironmentRejection,
    Fingerprint,
    FingerprintField,
    LeaseState,
    ReleaseCause,
)

T0 = datetime(2026, 12, 15, 9, 0, tzinfo=UTC)
DIGEST = "sha256:" + "a" * 64


def lease(previous: int = 0) -> EnvironmentLease:
    return EnvironmentLease.acquire(
        "lease-1", "env-1", "mission-1", "op-1", "holder-a", previous, T0, timedelta(minutes=5), "h"
    )


def fp(**values: str | None) -> Fingerprint:
    return Fingerprint.of({"target_revision": "r7", "artifact_digest": DIGEST, **values})


def code(error: pytest.ExceptionInfo[EnvironmentRejected]) -> EnvironmentRejection:
    return error.value.code


def test_acquire_advances_the_generation_and_starts_provisioning():
    first, second = lease(), lease(previous=4)
    assert (first.generation, second.generation) == (1, 5)
    assert first.state is LeaseState.PROVISIONING and first.live(T0)
    assert not first.usable(T0)  # Not ready until a probe is observed.


def test_unknown_fingerprint_fields_stay_unknown_and_change_the_digest():
    partial = fp()
    assert partial.get(FingerprintField.DATASET_REVISION) is None
    assert FingerprintField.DATASET_REVISION in partial.unknown
    assert partial.as_dict()["dataset_revision"] is None
    assert partial.digest != fp(dataset_revision="d1").digest
    assert (
        partial.digest
        == Fingerprint.of({"artifact_digest": DIGEST, "target_revision": "r7"}).digest
    )
    with pytest.raises(EnvironmentRejected):
        Fingerprint.of({"artifact_digest": "latest"})  # Mutable tags are not digests.
    with pytest.raises(EnvironmentRejected):
        Fingerprint.of({"guess": "x"})


def test_ready_requires_the_current_generation_holder_and_a_live_lease():
    current = lease()
    with pytest.raises(EnvironmentRejected) as stale:
        current.mark_ready(2, "holder-a", fp(), T0)
    assert code(stale) is EnvironmentRejection.STALE_GENERATION
    with pytest.raises(EnvironmentRejected) as other:
        current.mark_ready(1, "holder-b", fp(), T0)
    assert code(other) is EnvironmentRejection.NOT_HOLDER
    with pytest.raises(EnvironmentRejected) as late:
        current.mark_ready(1, "holder-a", fp(), T0 + timedelta(minutes=5))
    assert code(late) is EnvironmentRejection.LEASE_EXPIRED
    ready = current.mark_ready(1, "holder-a", fp(), T0)
    assert ready.usable(T0) and ready.mark_ready(1, "holder-a", fp(), T0) == ready
    with pytest.raises(EnvironmentRejected):
        ready.mark_ready(1, "holder-a", fp(dataset_revision="d2"), T0)


def test_an_expired_lease_is_never_renewed_and_is_fenced_into_cleanup():
    ready = lease().mark_ready(1, "holder-a", fp(), T0)
    renewed = ready.renew(1, "holder-a", T0 + timedelta(minutes=1), T0 + timedelta(minutes=9))
    assert renewed.expires_at == T0 + timedelta(minutes=9)
    late = T0 + timedelta(minutes=9)
    with pytest.raises(EnvironmentRejected) as expired:
        renewed.renew(1, "holder-a", late, late + timedelta(minutes=5))
    assert code(expired) is EnvironmentRejection.LEASE_EXPIRED
    fenced = renewed.expire(late)
    assert (fenced.state, fenced.cause) == (LeaseState.RELEASING, ReleaseCause.EXPIRED)
    assert fenced.expire(late) is fenced
    assert renewed.expire(T0) is renewed  # Not yet due.


def test_reset_invalidates_readiness_until_observed_again():
    ready = lease().mark_ready(1, "holder-a", fp(), T0)
    resetting = ready.reset_started(1, "holder-a", T0)
    assert resetting.state is LeaseState.PROVISIONING and resetting.fingerprint is None
    assert not resetting.usable(T0)


def test_only_an_empty_inventory_confirms_release():
    releasing = lease().release(1, "holder-a", ReleaseCause.CANCELLED)
    assert releasing.release(1, "holder-a", ReleaseCause.RELEASED) is releasing  # Idempotent.
    orphan = releasing.cleanup_observed(frozenset({"Job/ns/a"}), T0, "ops", timedelta(minutes=5))
    assert orphan.state is LeaseState.ORPHANED and orphan.orphan is not None
    assert (orphan.orphan.owner, orphan.orphan.attempts) == ("ops", 1)
    assert orphan.orphan.retry_at == T0 + timedelta(minutes=5)
    again = orphan.cleanup_observed(frozenset({"Job/ns/a"}), T0, "ops", timedelta(minutes=5))
    assert again.orphan is not None and again.orphan.attempts == 2
    released = again.cleanup_observed(frozenset(), T0, "ops", timedelta(minutes=5))
    assert released.state is LeaseState.RELEASED and released.orphan is None
    with pytest.raises(EnvironmentRejected):
        released.cleanup_observed(frozenset(), T0, "ops", timedelta(minutes=5))
    with pytest.raises(EnvironmentRejected):
        lease().cleanup_observed(frozenset(), T0, "ops", timedelta(minutes=5))


def test_v1_lease_documents_round_trip():
    ready = lease().mark_ready(1, "holder-a", fp(), T0)
    orphan = ready.release(
        1, "holder-a", ReleaseCause.READINESS_FAILED, "x" * 900
    ).cleanup_observed(frozenset({"Pod/ns/b"}), T0, "ops", timedelta(minutes=1))
    for value in (lease(), ready, orphan):
        assert decode_lease(encode_lease(value)) == value
    assert orphan.diagnostics is not None and len(orphan.diagnostics) == 500
