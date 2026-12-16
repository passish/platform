"""Offline contract tests for Phase 4 learning claims and procedure repairs.

All fixtures are synthetic. Nothing here touches services, disk, or the network.
"""

import unittest

from experiments.p04_learning.claims import Claim, Journal, Kind, Scope
from experiments.p04_learning.procedures import Failure, Procedure, Repair, Step, promote, propose

SCOPE = Scope("tenant-synthetic-a", "product-synthetic-1")
OTHER_TENANT = Scope("tenant-synthetic-b", "product-synthetic-1")
OTHER_PRODUCT = Scope("tenant-synthetic-a", "product-synthetic-2")
SUBJECT = "subject-synthetic-1"
OTHER_SUBJECT = "subject-synthetic-2"
KEY = "login.selector"
BLANKS = ("", "   ", "\t\n")
REPLAYS = ("dataset-synthetic-101", "dataset-synthetic-102")
OUTCOMES = (True, True)
NEW_LOCATOR = "css:[data-test=sign-in]"


def make_claim(
    *,
    scope: Scope = SCOPE,
    key: str = KEY,
    revision: int = 1,
    subject: str = SUBJECT,
    value: str = "css:#sign-in",
    kind: Kind = Kind.OBSERVED,
    source: str = "fixture:synthetic-run-1",
    effective: int = 10,
    recorded: int = 10,
    expires: int | None = None,
) -> Claim:
    return Claim(
        scope=scope,
        key=key,
        revision=revision,
        subject=subject,
        value=value,
        kind=kind,
        source=source,
        effective=effective,
        recorded=recorded,
        expires=expires,
    )


def make_steps() -> tuple[Step, ...]:
    return (
        Step("open", "url:/synthetic/login", "status is 200"),
        Step("click", "css:#sign-in", "dialog is visible"),
        Step("type", "css:#user", "value is synthetic-user"),
    )


def make_procedure(
    *,
    scope: Scope = SCOPE,
    key: str = "procedure.login",
    revision: int = 1,
    steps: tuple[Step, ...] | None = None,
) -> Procedure:
    return Procedure(
        scope=scope,
        key=key,
        revision=revision,
        steps=make_steps() if steps is None else steps,
    )


def make_failure(*, procedure: Procedure | None = None, index: int = 1) -> Failure:
    original = make_procedure() if procedure is None else procedure
    return Failure(procedure=original, index=index, reason="locator missing in synthetic replay")


def replace_step(steps: tuple[Step, ...], index: int, step: Step) -> tuple[Step, ...]:
    return steps[:index] + (step,) + steps[index + 1 :]


class ClaimValidationTests(unittest.TestCase):
    def test_kind_values_are_lowercase(self) -> None:
        self.assertEqual(Kind.OBSERVED.value, "observed")
        self.assertEqual(Kind.INFERRED.value, "inferred")
        self.assertEqual(Kind.APPROVED.value, "approved")
        self.assertEqual({member.name for member in Kind}, {"OBSERVED", "INFERRED", "APPROVED"})

    def test_valid_claim_is_accepted_and_frozen(self) -> None:
        claim = make_claim(expires=11)
        journal = Journal()
        journal.append(claim, expected=0)
        self.assertEqual(journal.view(SCOPE, SUBJECT, effective=10, recorded=10), (claim,))
        field = "value"
        with self.assertRaises(AttributeError):
            setattr(claim, field, "css:#tampered")
        field = "tenant"
        with self.assertRaises(AttributeError):
            setattr(SCOPE, field, "tenant-tampered")

    def test_blank_scope_parts_are_rejected(self) -> None:
        for blank in BLANKS:
            with self.subTest(part="tenant", blank=blank), self.assertRaises(ValueError):
                Journal().append(make_claim(scope=Scope(blank, "product-synthetic-1")), expected=0)
            with self.subTest(part="product", blank=blank), self.assertRaises(ValueError):
                Journal().append(make_claim(scope=Scope("tenant-synthetic-a", blank)), expected=0)

    def test_blank_claim_text_is_rejected(self) -> None:
        for blank in BLANKS:
            with self.subTest(field="key", blank=blank), self.assertRaises(ValueError):
                Journal().append(make_claim(key=blank), expected=0)
            with self.subTest(field="subject", blank=blank), self.assertRaises(ValueError):
                Journal().append(make_claim(subject=blank), expected=0)
            with self.subTest(field="value", blank=blank), self.assertRaises(ValueError):
                Journal().append(make_claim(value=blank), expected=0)
            with self.subTest(field="source", blank=blank), self.assertRaises(ValueError):
                Journal().append(make_claim(source=blank), expected=0)

    def test_boolean_integer_fields_are_rejected(self) -> None:
        with self.subTest(field="revision"), self.assertRaises(ValueError):
            Journal().append(make_claim(revision=True), expected=0)
        with self.subTest(field="effective"), self.assertRaises(ValueError):
            Journal().append(make_claim(effective=False, recorded=0), expected=0)
        with self.subTest(field="recorded"), self.assertRaises(ValueError):
            Journal().append(make_claim(effective=0, recorded=False), expected=0)
        with self.subTest(field="expires"), self.assertRaises(ValueError):
            Journal().append(make_claim(effective=0, recorded=0, expires=True), expected=0)

    def test_negative_times_and_revisions_are_rejected(self) -> None:
        with self.subTest(field="effective"), self.assertRaises(ValueError):
            Journal().append(make_claim(effective=-1), expected=0)
        with self.subTest(field="recorded"), self.assertRaises(ValueError):
            Journal().append(make_claim(recorded=-1), expected=0)
        with self.subTest(field="revision"), self.assertRaises(ValueError):
            Journal().append(make_claim(revision=0), expected=-1)

    def test_expiry_must_be_strictly_after_effective(self) -> None:
        for expires in (10, 9, 0):
            with self.subTest(expires=expires), self.assertRaises(ValueError):
                Journal().append(make_claim(effective=10, expires=expires), expected=0)
        journal = Journal()
        journal.append(make_claim(effective=10, expires=11), expected=0)

    def test_append_rejects_boolean_expected(self) -> None:
        journal = Journal()
        with self.assertRaises(ValueError):
            journal.append(make_claim(), expected=False)
        self.assertEqual(journal.view(SCOPE, SUBJECT, effective=99, recorded=99), ())
        journal.append(make_claim(), expected=0)

    def test_view_rejects_boolean_and_negative_cutoffs(self) -> None:
        journal = Journal()
        journal.append(make_claim(effective=1, recorded=1), expected=0)
        with self.subTest(cutoff="effective bool"), self.assertRaises(ValueError):
            journal.view(SCOPE, SUBJECT, effective=True, recorded=1)
        with self.subTest(cutoff="recorded bool"), self.assertRaises(ValueError):
            journal.view(SCOPE, SUBJECT, effective=1, recorded=True)
        with self.subTest(cutoff="effective negative"), self.assertRaises(ValueError):
            journal.view(SCOPE, SUBJECT, effective=-1, recorded=1)
        with self.subTest(cutoff="recorded negative"), self.assertRaises(ValueError):
            journal.view(SCOPE, SUBJECT, effective=1, recorded=-1)


class JournalTemporalTests(unittest.TestCase):
    def test_cutoffs_are_inclusive_and_both_apply(self) -> None:
        claim = make_claim(effective=10, recorded=3)
        journal = Journal()
        journal.append(claim, expected=0)
        self.assertEqual(journal.view(SCOPE, SUBJECT, effective=9, recorded=100), ())
        self.assertEqual(journal.view(SCOPE, SUBJECT, effective=10, recorded=100), (claim,))
        self.assertEqual(journal.view(SCOPE, SUBJECT, effective=100, recorded=2), ())
        self.assertEqual(journal.view(SCOPE, SUBJECT, effective=100, recorded=3), (claim,))
        self.assertEqual(journal.view(SCOPE, SUBJECT, effective=9, recorded=2), ())

    def test_recorded_cutoff_selects_known_correction(self) -> None:
        first = make_claim(value="css:#old", effective=10, recorded=10)
        correction = make_claim(revision=2, value="css:#new", effective=10, recorded=20)
        journal = Journal()
        journal.append(first, expected=0)
        journal.append(correction, expected=1)
        self.assertEqual(journal.view(SCOPE, SUBJECT, effective=15, recorded=15), (first,))
        self.assertEqual(journal.view(SCOPE, SUBJECT, effective=15, recorded=19), (first,))
        self.assertEqual(journal.view(SCOPE, SUBJECT, effective=15, recorded=20), (correction,))
        self.assertEqual(journal.view(SCOPE, SUBJECT, effective=15, recorded=99), (correction,))

    def test_retroactive_correction_is_visible_only_after_recording(self) -> None:
        first = make_claim(value="css:#old", effective=10, recorded=10)
        backdated = make_claim(revision=2, value="css:#new", effective=5, recorded=20)
        journal = Journal()
        journal.append(first, expected=0)
        journal.append(backdated, expected=1)
        self.assertEqual(journal.view(SCOPE, SUBJECT, effective=7, recorded=15), ())
        self.assertEqual(journal.view(SCOPE, SUBJECT, effective=12, recorded=15), (first,))
        self.assertEqual(journal.view(SCOPE, SUBJECT, effective=7, recorded=25), (backdated,))
        self.assertEqual(journal.view(SCOPE, SUBJECT, effective=12, recorded=25), (backdated,))

    def test_expiry_is_exclusive_at_the_boundary(self) -> None:
        claim = make_claim(effective=10, recorded=10, expires=20)
        journal = Journal()
        journal.append(claim, expected=0)
        self.assertEqual(journal.view(SCOPE, SUBJECT, effective=10, recorded=10), (claim,))
        self.assertEqual(journal.view(SCOPE, SUBJECT, effective=19, recorded=10), (claim,))
        self.assertEqual(journal.view(SCOPE, SUBJECT, effective=20, recorded=10), ())
        self.assertEqual(journal.view(SCOPE, SUBJECT, effective=21, recorded=99), ())

    def test_expired_revision_does_not_revive_older_revision(self) -> None:
        first = make_claim(value="css:#v1", effective=10, recorded=10)
        expiring = make_claim(revision=2, value="css:#v2", effective=10, recorded=20, expires=30)
        journal = Journal()
        journal.append(first, expected=0)
        journal.append(expiring, expected=1)
        self.assertEqual(journal.view(SCOPE, SUBJECT, effective=29, recorded=25), (expiring,))
        self.assertEqual(journal.view(SCOPE, SUBJECT, effective=30, recorded=25), ())
        self.assertEqual(journal.view(SCOPE, SUBJECT, effective=99, recorded=99), ())
        self.assertEqual(journal.view(SCOPE, SUBJECT, effective=30, recorded=15), (first,))

    def test_later_revision_restores_visibility_after_expiry(self) -> None:
        first = make_claim(value="css:#v1", effective=10, recorded=10)
        expiring = make_claim(revision=2, value="css:#v2", effective=10, recorded=20, expires=30)
        renewed = make_claim(revision=3, value="css:#v3", effective=40, recorded=50)
        journal = Journal()
        journal.append(first, expected=0)
        journal.append(expiring, expected=1)
        journal.append(renewed, expected=2)
        self.assertEqual(journal.view(SCOPE, SUBJECT, effective=35, recorded=55), ())
        self.assertEqual(journal.view(SCOPE, SUBJECT, effective=40, recorded=55), (renewed,))
        self.assertEqual(journal.view(SCOPE, SUBJECT, effective=40, recorded=45), ())


class JournalVersioningTests(unittest.TestCase):
    def test_sequential_revisions_are_accepted(self) -> None:
        journal = Journal()
        for revision in (1, 2, 3):
            claim = make_claim(revision=revision, value=f"v{revision}", recorded=10 * revision)
            journal.append(claim, expected=revision - 1)
        view = journal.view(SCOPE, SUBJECT, effective=99, recorded=99)
        self.assertEqual([claim.revision for claim in view], [3])

    def test_first_revision_requires_expected_zero(self) -> None:
        journal = Journal()
        with self.subTest(case="expected one on empty key"), self.assertRaises(ValueError):
            journal.append(make_claim(), expected=1)
        with self.subTest(case="revision two on empty key"), self.assertRaises(ValueError):
            journal.append(make_claim(revision=2), expected=0)
        with self.subTest(case="revision two expecting one"), self.assertRaises(ValueError):
            journal.append(make_claim(revision=2), expected=1)
        self.assertEqual(journal.view(SCOPE, SUBJECT, effective=99, recorded=99), ())
        journal.append(make_claim(), expected=0)

    def test_stale_and_skipped_revisions_are_rejected(self) -> None:
        journal = Journal()
        journal.append(make_claim(recorded=10), expected=0)
        second = make_claim(revision=2, value="css:#v2", recorded=20)
        journal.append(second, expected=1)
        cases = (
            ("duplicate revision", make_claim(revision=2, value="css:#dup", recorded=30), 1),
            ("stale expectation", make_claim(revision=3, value="css:#v3", recorded=30), 1),
            ("skipped revision", make_claim(revision=4, value="css:#v4", recorded=30), 2),
            ("future expectation", make_claim(revision=4, value="css:#v4", recorded=30), 3),
            ("restart", make_claim(revision=1, value="css:#v1", recorded=30), 0),
        )
        for name, claim, expected in cases:
            with self.subTest(case=name), self.assertRaises(ValueError):
                journal.append(claim, expected=expected)
        self.assertEqual(journal.view(SCOPE, SUBJECT, effective=99, recorded=99), (second,))
        journal.append(make_claim(revision=3, value="css:#v3", recorded=30), expected=2)

    def test_recorded_time_must_strictly_increase_per_key(self) -> None:
        journal = Journal()
        first = make_claim(recorded=20)
        journal.append(first, expected=0)
        for recorded in (20, 19, 0):
            with self.subTest(recorded=recorded), self.assertRaises(ValueError):
                journal.append(make_claim(revision=2, recorded=recorded), expected=1)
        self.assertEqual(journal.view(SCOPE, SUBJECT, effective=99, recorded=99), (first,))
        journal.append(make_claim(key="other.key", recorded=5), expected=0)
        journal.append(make_claim(revision=2, recorded=21), expected=1)

    def test_subject_is_fixed_per_key(self) -> None:
        journal = Journal()
        first = make_claim(recorded=10)
        journal.append(first, expected=0)
        with self.assertRaises(ValueError):
            journal.append(make_claim(revision=2, subject=OTHER_SUBJECT, recorded=20), expected=1)
        self.assertEqual(journal.view(SCOPE, SUBJECT, effective=99, recorded=99), (first,))
        self.assertEqual(journal.view(SCOPE, OTHER_SUBJECT, effective=99, recorded=99), ())

    def test_rejected_appends_leave_views_unchanged(self) -> None:
        journal = Journal()
        first = make_claim(recorded=10, expires=50)
        journal.append(first, expected=0)
        cutoffs = ((5, 5), (10, 10), (49, 99), (50, 99), (99, 99))

        def snapshot() -> tuple[tuple[Claim, ...], ...]:
            return tuple(
                journal.view(scope, subject, effective=effective, recorded=recorded)
                for scope in (SCOPE, OTHER_TENANT)
                for subject in (SUBJECT, OTHER_SUBJECT)
                for effective, recorded in cutoffs
            )

        before = snapshot()
        moved = make_claim(revision=2, subject=OTHER_SUBJECT, recorded=20)
        approved = make_claim(revision=2, kind=Kind.APPROVED, recorded=20)
        rejected: tuple[tuple[str, Claim, int, tuple[Scope, str] | None], ...] = (
            ("stale expectation", make_claim(revision=2, recorded=20), 0, None),
            ("skipped revision", make_claim(revision=3, recorded=20), 1, None),
            ("recorded regression", make_claim(revision=2, recorded=9), 1, None),
            ("subject change", moved, 1, None),
            ("unauthorized approval", approved, 1, None),
            ("mismatched authority", approved, 1, (OTHER_TENANT, SUBJECT)),
            ("foreign subject authority", approved, 1, (SCOPE, OTHER_SUBJECT)),
        )
        for name, claim, expected, authority in rejected:
            with self.subTest(case=name):
                with self.assertRaises(ValueError):
                    journal.append(claim, expected=expected, authority=authority)
                self.assertEqual(snapshot(), before)
        second = make_claim(revision=2, value="css:#v2", recorded=20)
        journal.append(second, expected=1)
        self.assertEqual(journal.view(SCOPE, SUBJECT, effective=99, recorded=99), (second,))


class JournalEvidenceAndScopeTests(unittest.TestCase):
    def test_contradictory_keys_coexist_sorted_by_key(self) -> None:
        journal = Journal()
        visible = make_claim(key="z.button.state", value="visible", recorded=10)
        hidden = make_claim(key="a.button.state", value="hidden", kind=Kind.INFERRED, recorded=11)
        absent = make_claim(key="m.button.state", value="absent", recorded=12)
        for claim in (visible, hidden, absent):
            journal.append(claim, expected=0)
        view = journal.view(SCOPE, SUBJECT, effective=99, recorded=99)
        self.assertIsInstance(view, tuple)
        self.assertEqual(view, (hidden, absent, visible))
        self.assertEqual(
            [claim.key for claim in view], ["a.button.state", "m.button.state", "z.button.state"]
        )

    def test_view_filters_by_subject(self) -> None:
        journal = Journal()
        mine = make_claim(key="a.key", recorded=10)
        theirs = make_claim(key="b.key", subject=OTHER_SUBJECT, recorded=10)
        journal.append(mine, expected=0)
        journal.append(theirs, expected=0)
        self.assertEqual(journal.view(SCOPE, SUBJECT, effective=99, recorded=99), (mine,))
        self.assertEqual(journal.view(SCOPE, OTHER_SUBJECT, effective=99, recorded=99), (theirs,))

    def test_scopes_are_isolated(self) -> None:
        journal = Journal()
        local = make_claim(value="css:#tenant-a", recorded=10)
        foreign = make_claim(scope=OTHER_TENANT, value="css:#tenant-b", recorded=5)
        product = make_claim(scope=OTHER_PRODUCT, value="css:#product-2", recorded=1)
        journal.append(local, expected=0)
        journal.append(foreign, expected=0)
        journal.append(product, expected=0)
        self.assertEqual(journal.view(SCOPE, SUBJECT, effective=99, recorded=99), (local,))
        self.assertEqual(journal.view(OTHER_TENANT, SUBJECT, effective=99, recorded=99), (foreign,))
        self.assertEqual(
            journal.view(OTHER_PRODUCT, SUBJECT, effective=99, recorded=99), (product,)
        )

    def test_revisions_are_tracked_per_scope(self) -> None:
        journal = Journal()
        journal.append(make_claim(recorded=10), expected=0)
        second = make_claim(revision=2, recorded=20)
        journal.append(second, expected=1)
        with self.assertRaises(ValueError):
            journal.append(make_claim(scope=OTHER_TENANT, revision=3, recorded=30), expected=2)
        self.assertEqual(journal.view(OTHER_TENANT, SUBJECT, effective=99, recorded=99), ())
        foreign = make_claim(scope=OTHER_TENANT, recorded=1)
        journal.append(foreign, expected=0)
        self.assertEqual(journal.view(SCOPE, SUBJECT, effective=99, recorded=99), (second,))
        self.assertEqual(journal.view(OTHER_TENANT, SUBJECT, effective=99, recorded=99), (foreign,))


class JournalAuthorityTests(unittest.TestCase):
    def test_approved_claim_requires_matching_authority(self) -> None:
        approved = make_claim(kind=Kind.APPROVED)
        cases: tuple[tuple[str, tuple[Scope, str] | None], ...] = (
            ("missing", None),
            ("other tenant", (OTHER_TENANT, SUBJECT)),
            ("other product", (OTHER_PRODUCT, SUBJECT)),
            ("other subject", (SCOPE, OTHER_SUBJECT)),
        )
        journal = Journal()
        for name, authority in cases:
            with self.subTest(case=name):
                with self.assertRaises(ValueError):
                    journal.append(approved, expected=0, authority=authority)
                self.assertEqual(journal.view(SCOPE, SUBJECT, effective=99, recorded=99), ())

    def test_authority_for_one_scope_does_not_cover_another(self) -> None:
        journal = Journal()
        journal.append(make_claim(kind=Kind.APPROVED), expected=0, authority=(SCOPE, SUBJECT))
        foreign = make_claim(scope=OTHER_TENANT, kind=Kind.APPROVED)
        with self.assertRaises(ValueError):
            journal.append(foreign, expected=0, authority=(SCOPE, SUBJECT))
        self.assertEqual(journal.view(OTHER_TENANT, SUBJECT, effective=99, recorded=99), ())

    def test_submitted_kinds_are_preserved(self) -> None:
        journal = Journal()
        observed = make_claim(key="a.observed", kind=Kind.OBSERVED)
        inferred = make_claim(key="b.inferred", kind=Kind.INFERRED)
        approved = make_claim(key="c.approved", kind=Kind.APPROVED)
        journal.append(observed, expected=0)
        journal.append(inferred, expected=0)
        journal.append(approved, expected=0, authority=(SCOPE, SUBJECT))
        view = journal.view(SCOPE, SUBJECT, effective=99, recorded=99)
        self.assertEqual(view, (observed, inferred, approved))
        self.assertEqual(
            [claim.kind for claim in view], [Kind.OBSERVED, Kind.INFERRED, Kind.APPROVED]
        )

    def test_unapproved_revision_cannot_overwrite_approved_key(self) -> None:
        approved = make_claim(kind=Kind.APPROVED, expires=30)
        journal = Journal()
        journal.append(approved, expected=0, authority=(SCOPE, SUBJECT))
        authorities: tuple[tuple[Scope, str] | None, ...] = (None, (SCOPE, SUBJECT))
        for kind in (Kind.OBSERVED, Kind.INFERRED):
            for authority in authorities:
                for effective in (10, 40):
                    later = make_claim(
                        revision=2, value="css:#later", kind=kind, effective=effective, recorded=20
                    )
                    with self.subTest(kind=kind, authority=authority, effective=effective):
                        with self.assertRaises(ValueError):
                            journal.append(later, expected=1, authority=authority)
                        current = journal.view(SCOPE, SUBJECT, effective=20, recorded=99)
                        self.assertEqual(current, (approved,))
                        expired = journal.view(SCOPE, SUBJECT, effective=99, recorded=99)
                        self.assertEqual(expired, ())

    def test_lower_authority_source_coexists_on_its_own_key(self) -> None:
        approved = make_claim(value="30 days", kind=Kind.APPROVED)
        first = make_claim(key=f"{KEY}.browser", value="30 days", recorded=11)
        second = make_claim(key=f"{KEY}.browser", revision=2, value="14 days", recorded=12)
        journal = Journal()
        journal.append(approved, expected=0, authority=(SCOPE, SUBJECT))
        journal.append(first, expected=0)
        journal.append(second, expected=1)
        view = journal.view(SCOPE, SUBJECT, effective=99, recorded=99)
        self.assertEqual(view, (approved, second))
        self.assertEqual([claim.kind for claim in view], [Kind.APPROVED, Kind.OBSERVED])

    def test_approved_correction_needs_current_revision_and_authority(self) -> None:
        original = make_claim(kind=Kind.APPROVED)
        correction = make_claim(revision=2, value="css:#fixed", kind=Kind.APPROVED, recorded=20)
        journal = Journal()
        journal.append(original, expected=0, authority=(SCOPE, SUBJECT))
        journal.append(correction, expected=1, authority=(SCOPE, SUBJECT))
        stale = make_claim(revision=2, value="css:#stale", kind=Kind.APPROVED, recorded=30)
        third = make_claim(revision=3, value="css:#third", kind=Kind.APPROVED, recorded=30)
        rejected: tuple[tuple[str, Claim, int, tuple[Scope, str] | None], ...] = (
            ("stale revision", stale, 1, (SCOPE, SUBJECT)),
            ("missing authority", third, 2, None),
            ("other tenant authority", third, 2, (OTHER_TENANT, SUBJECT)),
            ("other subject authority", third, 2, (SCOPE, OTHER_SUBJECT)),
        )
        for name, claim, expected, authority in rejected:
            with self.subTest(case=name):
                with self.assertRaises(ValueError):
                    journal.append(claim, expected=expected, authority=authority)
                current = journal.view(SCOPE, SUBJECT, effective=99, recorded=99)
                self.assertEqual(current, (correction,))
        before = journal.view(SCOPE, SUBJECT, effective=99, recorded=19)
        self.assertEqual(before, (original,))
        journal.append(third, expected=2, authority=(SCOPE, SUBJECT))
        self.assertEqual(journal.view(SCOPE, SUBJECT, effective=99, recorded=99), (third,))


class ProcedureValidationTests(unittest.TestCase):
    def test_valid_records_are_frozen(self) -> None:
        procedure = make_procedure()
        failure = make_failure(procedure=procedure)
        self.assertIsInstance(procedure.steps, tuple)
        self.assertIs(failure.procedure, procedure)
        field = "locator"
        with self.assertRaises(AttributeError):
            setattr(procedure.steps[1], field, "css:#tampered")
        field = "steps"
        with self.assertRaises(AttributeError):
            setattr(procedure, field, ())

    def test_blank_step_text_is_rejected(self) -> None:
        for blank in BLANKS:
            with self.subTest(field="action", blank=blank), self.assertRaises(ValueError):
                make_procedure(steps=(Step(blank, "css:#a", "visible"),))
            with self.subTest(field="locator", blank=blank), self.assertRaises(ValueError):
                make_procedure(steps=(Step("click", blank, "visible"),))
            with self.subTest(field="assertion", blank=blank), self.assertRaises(ValueError):
                make_procedure(steps=(Step("click", "css:#a", blank),))

    def test_blank_procedure_and_failure_text_is_rejected(self) -> None:
        for blank in BLANKS:
            with self.subTest(field="key", blank=blank), self.assertRaises(ValueError):
                make_procedure(key=blank)
            with self.subTest(field="tenant", blank=blank), self.assertRaises(ValueError):
                make_procedure(scope=Scope(blank, "product-synthetic-1"))
            with self.subTest(field="reason", blank=blank), self.assertRaises(ValueError):
                Failure(procedure=make_procedure(), index=1, reason=blank)

    def test_boolean_integer_fields_are_rejected(self) -> None:
        with self.subTest(field="revision"), self.assertRaises(ValueError):
            make_procedure(revision=True)
        with self.subTest(field="index"), self.assertRaises(ValueError):
            make_failure(index=True)
        with self.subTest(field="index false"), self.assertRaises(ValueError):
            make_failure(index=False)

    def test_failure_index_must_reference_a_step(self) -> None:
        for index in (-1, 3, 99):
            with self.subTest(index=index), self.assertRaises(ValueError):
                make_failure(index=index)
        for index in (0, 1, 2):
            with self.subTest(index=index):
                self.assertEqual(make_failure(index=index).index, index)


class ProposeTests(unittest.TestCase):
    def test_propose_replaces_only_the_failing_locator(self) -> None:
        original = make_procedure()
        failure = make_failure(procedure=original)
        repair = propose(failure, NEW_LOCATOR)
        candidate = repair.candidate
        self.assertIs(repair.failure, failure)
        self.assertEqual(candidate.scope, original.scope)
        self.assertEqual(candidate.key, original.key)
        self.assertEqual(candidate.revision, original.revision + 1)
        self.assertIsInstance(candidate.steps, tuple)
        self.assertEqual(len(candidate.steps), len(original.steps))
        self.assertEqual(candidate.steps[0], original.steps[0])
        self.assertEqual(candidate.steps[2], original.steps[2])
        self.assertEqual(candidate.steps[1], Step("click", NEW_LOCATOR, "dialog is visible"))

    def test_propose_preserves_original_and_failure_evidence(self) -> None:
        original = make_procedure()
        failure = make_failure(procedure=original)
        propose(failure, NEW_LOCATOR)
        self.assertEqual(original, make_procedure())
        self.assertEqual(original.steps[1].locator, "css:#sign-in")
        self.assertEqual(failure, make_failure())
        self.assertIs(failure.procedure, original)

    def test_propose_rejects_unchanged_or_blank_locator(self) -> None:
        failure = make_failure()
        with self.subTest(case="unchanged"), self.assertRaises(ValueError):
            propose(failure, "css:#sign-in")
        for blank in BLANKS:
            with self.subTest(case="blank", blank=blank), self.assertRaises(ValueError):
                propose(failure, blank)
        self.assertEqual(failure, make_failure())

    def test_propose_targets_the_failing_index(self) -> None:
        repair = propose(make_failure(index=2), "css:#username")
        self.assertEqual(repair.candidate.steps[:2], make_steps()[:2])
        self.assertEqual(repair.candidate.steps[2].locator, "css:#username")


class RepairInvariantTests(unittest.TestCase):
    def assert_rejected_repair(self, candidate: Procedure) -> None:
        failure = make_failure()
        with self.assertRaises(ValueError):
            repair = Repair(failure=failure, candidate=candidate)
            promote(
                repair,
                current=failure.procedure,
                replays=REPLAYS,
                outcomes=OUTCOMES,
                reviewed=True,
            )
        self.assertEqual(failure, make_failure())

    def test_manual_repair_matching_proposal_is_promotable(self) -> None:
        failure = make_failure()
        candidate = make_procedure(
            revision=2,
            steps=replace_step(make_steps(), 1, Step("click", NEW_LOCATOR, "dialog is visible")),
        )
        repair = Repair(failure=failure, candidate=candidate)
        self.assertEqual(repair, propose(failure, NEW_LOCATOR))
        promoted = promote(
            repair, current=failure.procedure, replays=REPLAYS, outcomes=OUTCOMES, reviewed=True
        )
        self.assertEqual(promoted, candidate)

    def test_manual_repair_changing_the_failing_assertion_is_rejected(self) -> None:
        steps = replace_step(make_steps(), 1, Step("click", NEW_LOCATOR, "dialog is hidden"))
        self.assert_rejected_repair(make_procedure(revision=2, steps=steps))

    def test_manual_repair_changing_the_failing_action_is_rejected(self) -> None:
        steps = replace_step(make_steps(), 1, Step("hover", NEW_LOCATOR, "dialog is visible"))
        self.assert_rejected_repair(make_procedure(revision=2, steps=steps))

    def test_manual_repair_changing_other_steps_is_rejected(self) -> None:
        repaired = replace_step(make_steps(), 1, Step("click", NEW_LOCATOR, "dialog is visible"))
        variants = (
            ("other locator", replace_step(repaired, 0, Step("open", "url:/x", "status is 200"))),
            ("other assertion", replace_step(repaired, 2, Step("type", "css:#user", "empty"))),
            ("added step", (*repaired, Step("submit", "css:#go", "signed in"))),
            ("removed step", repaired[:2]),
            ("reordered", (repaired[0], repaired[2], repaired[1])),
        )
        for name, steps in variants:
            with self.subTest(case=name):
                self.assert_rejected_repair(make_procedure(revision=2, steps=steps))

    def test_manual_repair_with_unchanged_locator_is_rejected(self) -> None:
        self.assert_rejected_repair(make_procedure(revision=2))

    def test_manual_repair_with_wrong_revision_is_rejected(self) -> None:
        steps = replace_step(make_steps(), 1, Step("click", NEW_LOCATOR, "dialog is visible"))
        for revision in (1, 3):
            with self.subTest(revision=revision):
                self.assert_rejected_repair(make_procedure(revision=revision, steps=steps))

    def test_manual_repair_with_other_identity_is_rejected(self) -> None:
        steps = replace_step(make_steps(), 1, Step("click", NEW_LOCATOR, "dialog is visible"))
        renamed = make_procedure(key="procedure.other", revision=2, steps=steps)
        moved = make_procedure(scope=OTHER_TENANT, revision=2, steps=steps)
        with self.subTest(case="key"):
            self.assert_rejected_repair(renamed)
        with self.subTest(case="scope"):
            self.assert_rejected_repair(moved)


class PromoteTests(unittest.TestCase):
    def test_promote_returns_candidate_and_preserves_evidence(self) -> None:
        original = make_procedure()
        failure = make_failure(procedure=original)
        repair = propose(failure, NEW_LOCATOR)
        promoted = promote(
            repair, current=original, replays=REPLAYS, outcomes=OUTCOMES, reviewed=True
        )
        self.assertEqual(promoted, repair.candidate)
        self.assertEqual(promoted.revision, 2)
        self.assertEqual(promoted.steps[1].locator, NEW_LOCATOR)
        self.assertEqual(original, make_procedure())
        self.assertEqual(original.steps[1].locator, "css:#sign-in")
        self.assertIs(repair.failure, failure)
        self.assertIs(failure.procedure, original)
        self.assertEqual(failure, make_failure())

    def test_promote_accepts_more_than_two_fresh_datasets(self) -> None:
        failure = make_failure()
        repair = propose(failure, NEW_LOCATOR)
        promoted = promote(
            repair,
            current=make_procedure(),
            replays=(*REPLAYS, "dataset-synthetic-103"),
            outcomes=(True, True, True),
            reviewed=True,
        )
        self.assertEqual(promoted, repair.candidate)

    def test_promote_rejects_stale_original(self) -> None:
        repair = propose(make_failure(), NEW_LOCATOR)
        advanced = make_procedure(revision=2)
        with self.assertRaises(ValueError):
            promote(repair, current=advanced, replays=REPLAYS, outcomes=OUTCOMES, reviewed=True)
        with self.assertRaises(ValueError):
            promote(
                repair,
                current=repair.candidate,
                replays=REPLAYS,
                outcomes=OUTCOMES,
                reviewed=True,
            )

    def test_promote_rejects_altered_original_at_same_revision(self) -> None:
        repair = propose(make_failure(), NEW_LOCATOR)
        drifted = Step("click", "css:#x", "dialog is visible")
        variants = (
            ("assertion", replace_step(make_steps(), 2, Step("type", "css:#user", "empty"))),
            ("locator", replace_step(make_steps(), 1, drifted)),
            ("length", make_steps()[:2]),
        )
        for name, steps in variants:
            altered = make_procedure(steps=steps)
            with self.subTest(case=name), self.assertRaises(ValueError):
                promote(repair, current=altered, replays=REPLAYS, outcomes=OUTCOMES, reviewed=True)
        with self.subTest(case="scope"), self.assertRaises(ValueError):
            promote(
                repair,
                current=make_procedure(scope=OTHER_TENANT),
                replays=REPLAYS,
                outcomes=OUTCOMES,
                reviewed=True,
            )

    def test_promote_requires_review(self) -> None:
        repair = propose(make_failure(), NEW_LOCATOR)
        with self.assertRaises(ValueError):
            promote(
                repair, current=make_procedure(), replays=REPLAYS, outcomes=OUTCOMES, reviewed=False
            )

    def test_promote_rejects_invalid_replay_evidence(self) -> None:
        failure = make_failure()
        repair = propose(failure, NEW_LOCATOR)
        cases: tuple[tuple[str, tuple[str, ...], tuple[bool, ...]], ...] = (
            ("no replays", (), ()),
            ("single replay", ("dataset-synthetic-101",), (True,)),
            ("duplicate dataset", ("dataset-synthetic-101", "dataset-synthetic-101"), OUTCOMES),
            ("duplicate among three", (*REPLAYS, "dataset-synthetic-101"), (True, True, True)),
            ("empty dataset", ("", "dataset-synthetic-102"), OUTCOMES),
            ("blank dataset", ("dataset-synthetic-101", "   "), OUTCOMES),
            ("failed replay", REPLAYS, (True, False)),
            ("all failed", REPLAYS, (False, False)),
            ("missing outcome", REPLAYS, (True,)),
            ("extra outcome", REPLAYS, (True, True, True)),
        )
        for name, replays, outcomes in cases:
            with self.subTest(case=name), self.assertRaises(ValueError):
                promote(
                    repair,
                    current=make_procedure(),
                    replays=replays,
                    outcomes=outcomes,
                    reviewed=True,
                )
        self.assertEqual(repair, propose(make_failure(), NEW_LOCATOR))
        self.assertEqual(failure, make_failure())

    def test_rejected_promotion_leaves_original_usable(self) -> None:
        original = make_procedure()
        repair = propose(make_failure(procedure=original), NEW_LOCATOR)
        with self.assertRaises(ValueError):
            promote(repair, current=original, replays=REPLAYS, outcomes=OUTCOMES, reviewed=False)
        self.assertEqual(original, make_procedure())
        promoted = promote(
            repair, current=original, replays=REPLAYS, outcomes=OUTCOMES, reviewed=True
        )
        self.assertEqual(promoted, repair.candidate)


if __name__ == "__main__":
    unittest.main()
