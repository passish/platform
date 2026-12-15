"""BC11 lease rules without infrastructure (#49)."""

from dataclasses import replace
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
    WriteOperation,
    Writer,
)

T0 = datetime(2026, 12, 15, 9, 0, tzinfo=UTC)
DIGEST = "sha256:" + "a" * 64


def lease(previous: int = 0) -> EnvironmentLease:
    return EnvironmentLease.acquire(
        "lease-1", "env-1", "mission-1", "op-1", "holder-a", previous, T0, timedelta(minutes=5), "h"
    )


def writer(
    op: WriteOperation = WriteOperation.PROVISION, deadline: timedelta = timedelta(minutes=3)
) -> Writer:
    return Writer("w-1", op, T0 + deadline, T0 + deadline + timedelta(seconds=30))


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
    resetting = ready.reset_started(1, "holder-a", T0, writer(WriteOperation.RESET))
    assert resetting.state is LeaseState.PROVISIONING and resetting.fingerprint is None
    assert not resetting.usable(T0) and resetting.writer is not None
    with pytest.raises(EnvironmentRejected):  # Not observable while the reset writes.
        resetting.mark_ready(1, "holder-a", fp(), T0)
    settled = resetting.settle_write("w-1", T0)
    assert settled.writer is None and settled.mark_ready(1, "holder-a", fp(), T0).usable(T0)


def test_only_an_empty_inventory_confirms_release():
    releasing = lease().release(1, "holder-a", ReleaseCause.CANCELLED)
    assert releasing.release(1, "holder-a", ReleaseCause.RELEASED) is releasing  # Idempotent.
    orphan = releasing.cleanup_observed(
        frozenset({"Job/ns/a"}), T0, T0, "ops", timedelta(minutes=5)
    )
    assert orphan.state is LeaseState.ORPHANED and orphan.orphan is not None
    assert (orphan.orphan.owner, orphan.orphan.attempts) == ("ops", 1)
    assert orphan.orphan.retry_at == T0 + timedelta(minutes=5)
    again = orphan.cleanup_observed(frozenset({"Job/ns/a"}), T0, T0, "ops", timedelta(minutes=5))
    assert again.orphan is not None and again.orphan.attempts == 2
    released = again.cleanup_observed(frozenset(), T0, T0, "ops", timedelta(minutes=5))
    assert released.state is LeaseState.RELEASED and released.orphan is None
    with pytest.raises(EnvironmentRejected):
        released.cleanup_observed(frozenset(), T0, T0, "ops", timedelta(minutes=5))
    with pytest.raises(EnvironmentRejected):
        lease().cleanup_observed(frozenset(), T0, T0, "ops", timedelta(minutes=5))


def test_v1_lease_documents_round_trip():
    ready = lease().mark_ready(1, "holder-a", fp(), T0)
    orphan = ready.release(
        1, "holder-a", ReleaseCause.READINESS_FAILED, "x" * 900
    ).cleanup_observed(frozenset({"Pod/ns/b"}), T0, T0, "ops", timedelta(minutes=1))
    writing = lease().begin_write(T0, writer())
    for value in (
        lease(),
        ready,
        orphan,
        writing,
        writing.release(1, "holder-a", ReleaseCause.CANCELLED),
    ):
        assert decode_lease(encode_lease(value)) == value
    assert orphan.diagnostics is not None and len(orphan.diagnostics) == 500


def test_cleanup_cannot_confirm_release_before_the_writer_is_fenced():
    writing = lease().begin_write(T0, writer())
    with pytest.raises(EnvironmentRejected):  # One writer at a time until it is fenced.
        writing.begin_write(
            T0,
            Writer(
                "w-2",
                WriteOperation.PROVISION,
                T0 + timedelta(minutes=1),
                T0 + timedelta(minutes=2),
            ),
        )
    releasing = writing.release(1, "holder-a", ReleaseCause.RELEASED)
    assert releasing.writer == writing.writer  # Release does not settle the write.
    early = releasing.cleanup_observed(frozenset(), T0, T0, "ops", timedelta(minutes=5))
    assert early.state is LeaseState.ORPHANED and early.orphan is not None
    assert early.orphan.remaining == frozenset({"writer:provision:w-1"})
    assert early.orphan.retry_at == T0 + timedelta(minutes=3, seconds=30)
    # Time is never a fence: long after the deadline and recheck, still unresolved.
    later = T0 + timedelta(hours=1)
    late = early.cleanup_observed(frozenset(), later, later, "ops", timedelta(minutes=5))
    assert late.state is LeaseState.ORPHANED and late.orphan is not None
    assert late.orphan.retry_at == later + timedelta(minutes=5)
    # Positive evidence counts only for an inventory that began after it was recorded.
    fenced = late.writer_fenced("w-1", later)
    assert fenced.writer is not None and fenced.writer.fenced_at == later
    assert fenced.writer_fenced("w-2", later) is fenced
    stale = fenced.cleanup_observed(
        frozenset(), later - timedelta(seconds=1), later, "ops", timedelta(minutes=5)
    )
    assert stale.state is LeaseState.ORPHANED
    fresh = fenced.cleanup_observed(frozenset(), later, later, "ops", timedelta(minutes=5))
    assert fresh.state is LeaseState.RELEASED and fresh.writer is None
    with pytest.raises(EnvironmentRejected):  # Fence evidence is only for cleanup.
        writing.writer_fenced("w-1", later)
    unknown = early.write_unresolved("w-1", "TimeoutError: request timed out")
    assert unknown.writer is not None and unknown.writer.outcome is not None
    assert unknown.write_unresolved("w-2", "x") is unknown
    # A writer that returns makes cleanup due again at once.
    settled = early.settle_write("w-1", T0 + timedelta(minutes=1))
    assert settled.writer is None and settled.orphan is not None
    assert settled.orphan.retry_at == T0 + timedelta(minutes=1)
    assert early.settle_write("other", T0) is early


def test_a_write_must_end_by_lease_expiry_and_needs_a_provisioning_lease():
    with pytest.raises(EnvironmentRejected):
        lease().begin_write(T0, writer(deadline=timedelta(minutes=6)))
    ready = lease().mark_ready(1, "holder-a", fp(), T0)
    with pytest.raises(EnvironmentRejected):
        ready.begin_write(T0, writer())
    with pytest.raises(EnvironmentRejected):  # Ready is never recorded mid-write.
        replace(ready, writer=writer())
