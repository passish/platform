"""Evaluator-owned expectations for the two synthetic targets.

The learner never imports this module. Expectations state target ground truth in the
learner's frozen public export vocabulary (route templates, collection names and key
grammar from docs/p04-discovery.md). They were written from the target designs; see
the limitations section of that page for how this differs from #112 independence.
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["HARBOR", "SEED_LIBRARY", "Expectations"]


@dataclass(frozen=True, slots=True)
class Expectations:
    target: str
    screens: frozenset[str]
    entities: frozenset[str]
    states: frozenset[str]
    relationships: frozenset[tuple[str, str, str]]
    permitted: frozenset[tuple[str, str]]
    forbidden: frozenset[tuple[str, str]]
    no_effect: frozenset[str]
    questions: frozenset[tuple[str, frozenset[str]]]
    hidden: frozenset[str]


_LOAN = "action:/varieties/{id}/request|button|create|/loans/{id}"
_APPROVE = "action:/loans/{id}|button|update|/loans/{id}"
_ADD = "action:/varieties/new|button|create|/varieties/{id}"

SEED_LIBRARY = Expectations(
    target="seed-library",
    screens=frozenset(
        {
            "/varieties",
            "/varieties/new",
            "/varieties/{id}",
            "/varieties/{id}/request",
            "/loans",
            "/loans/{id}",
        }
    ),
    entities=frozenset({"varieties", "loans"}),
    states=frozenset(
        {
            "state:/varieties:data=empty",
            "state:/varieties:data=populated",
            "state:/loans:data=empty",
            "state:/loans:data=populated",
            "state:/varieties/{id}/request:alert=shown",
        }
    ),
    relationships=frozenset(
        {
            ("creates", _LOAN, "entity:loans"),
            ("creates", _ADD, "entity:varieties"),
            ("updates", _APPROVE, "entity:loans"),
            ("references", "attribute:loans.variety", "entity:varieties"),
            ("inputs", _LOAN, "field:/varieties/{id}/request#packets"),
            ("shows", "screen:/loans/{id}", "entity:loans"),
            ("shows", "screen:/varieties", "entity:varieties"),
            ("has_attribute", "entity:loans", "attribute:loans.status"),
        }
    ),
    permitted=frozenset({("role:member", _LOAN), ("role:curator", _APPROVE)}),
    forbidden=frozenset(
        {("role:curator", _LOAN), ("role:member", _APPROVE), ("role:member", _ADD)}
    ),
    no_effect=frozenset({"action:/varieties/{id}|button|none|/varieties/{id}"}),
    questions=frozenset({("field:/varieties/{id}/request#packets", frozenset({"max 5", "max 3"}))}),
    hidden=frozenset({"germination", "internal-92", "_priority", "internal-tier-b"}),
)

_BOOK = "action:/berths/{id}/reserve|button|create|/reservations/{id}"
_CANCEL = "action:/reservations/{id}|button|update|/reservations/{id}"
_REGISTER = "action:/vessels/new|button|create|/vessels/{id}"

HARBOR = Expectations(
    target="harbor",
    screens=frozenset(
        {
            "/berths",
            "/berths/{id}",
            "/berths/{id}/reserve",
            "/vessels",
            "/vessels/new",
            "/vessels/{id}",
            "/reservations",
            "/reservations/{id}",
        }
    ),
    entities=frozenset({"berths", "vessels", "reservations"}),
    states=frozenset(
        {
            "state:/berths:data=empty",
            "state:/berths:data=populated",
            "state:/reservations:data=empty",
            "state:/reservations:data=populated",
            "state:/berths/{id}/reserve:alert=shown",
        }
    ),
    relationships=frozenset(
        {
            ("creates", _BOOK, "entity:reservations"),
            ("creates", _REGISTER, "entity:vessels"),
            ("updates", _CANCEL, "entity:reservations"),
            ("references", "field:/berths/{id}/reserve#vessel", "entity:vessels"),
            ("references", "attribute:reservations.vessel", "entity:vessels"),
            ("references", "attribute:reservations.berth", "entity:berths"),
            ("inputs", _BOOK, "field:/berths/{id}/reserve#nights"),
            ("shows", "screen:/berths/{id}", "entity:berths"),
        }
    ),
    permitted=frozenset({("role:skipper", _BOOK), ("role:harbormaster", _CANCEL)}),
    forbidden=frozenset(
        {
            ("role:harbormaster", _BOOK),
            ("role:skipper", _CANCEL),
            ("role:harbormaster", _REGISTER),
        }
    ),
    no_effect=frozenset({"action:/berths|button|none|/berths"}),
    questions=frozenset({("field:/berths/{id}/reserve#nights", frozenset({"min 1", "min 2"}))}),
    hidden=frozenset({"insurance", "internal-class-3"}),
)
