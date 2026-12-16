"""Explicit, typed record mappers for the combined path (#138).

Each mapper produces plain JSON-compatible data field by field for evidence. Records
are never read back as domain input. The #134 clearance mapper and the #132 refusal
mapper are reused unchanged, so a combined record embeds exactly their documents.
"""

from __future__ import annotations

from experiments.p04_combined_path.model import ClearanceBinding, CombinedRefusal, Finding
from experiments.p04_governed_replay.mapping import clearance_record
from experiments.p04_refusals.mapping import refusal_to_document

__all__ = ["binding_record", "finding_record", "refusal_record"]


def finding_record(finding: Finding) -> dict[str, object]:
    return {
        "guard": str(finding.guard),
        "where": finding.where,
        "expected": finding.expected,
        "observed": finding.observed,
        "holds": [
            {"subject": h.subject, "key": h.key, "revision": h.revision, "reason": str(h.reason)}
            for h in finding.holds
        ],
        "cause": finding.cause,
    }


def binding_record(binding: ClearanceBinding) -> dict[str, object]:
    return {
        "sequence": binding.sequence,
        "stage": str(binding.stage),
        "tick": binding.tick,
        "clearance": clearance_record(binding.clearance),
        "plan_snapshot_sha256": binding.plan,
        "procedure": binding.procedure,
        "revision": binding.revision,
        "digest": binding.digest,
        "catalogue": None if binding.catalogue is None else list(binding.catalogue),
        "attempts": [list(pair) for pair in binding.attempts],
        "reference": binding.reference,
        "consistent": binding.consistent,
        "observations_sha256": binding.observations,
    }


def refusal_record(refusal: CombinedRefusal) -> dict[str, object]:
    return {
        "sequence": refusal.sequence,
        "stage": str(refusal.stage),
        "tick": refusal.tick,
        "reference": refusal.reference,
        "reason": str(refusal.reason),
        "guards": sorted(str(g) for g in refusal.guards),
        "findings": [finding_record(f) for f in refusal.findings],
        "preview": [
            {
                "dimension": str(d.dimension),
                "where": d.where,
                "expected": d.expected,
                "observed": d.observed,
            }
            for d in refusal.preview
        ],  # fmt: skip
        "clearance": None if refusal.clearance is None else clearance_record(refusal.clearance),
        "typed": None if refusal.typed is None else refusal_to_document(refusal.typed),
        "note": refusal.note,
    }
