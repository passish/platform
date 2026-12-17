"""Static, input-only validator for the prereg-3 P3 public cases (P3-G3).

It reads only files in this directory, ``../protocol.json`` and ``../coverage.md``.
It never imports or runs the frozen system, a target, the evaluator, a binding, a
stub or an existing test. Target facts below were transcribed from the text of
``experiments/p04_discovery/targets/{common,seed_library,harbor}.py`` (identical to
``b0f73ae``; digests in ``inputs.json``). The fresh-dataset derivation restates
the targets' documented ``fresh-<n>`` generator with the standard library only.

Run from the repository root:

    uv run --frozen python experiments/p04_acceptance_3/public/validate.py
    uv run --frozen python experiments/p04_acceptance_3/public/validate.py --self-test
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import random
import re
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import jsonschema

HERE = Path(__file__).resolve().parent
DESIGN = HERE.parent
DESIGN_COMMIT = "ba817ad9775354c14b50f8f6441ffa435de04724"
H_DIGEST = "d935c02b1d99b590c31622d6c41933ebe3e55828dcd41f87c019b5ea9e67783a"

Json = Any

# --- target facts transcribed from the target source text -------------------------

SL_WORDS = ("Ruby", "Golden", "Winter", "Early", "Purple", "Striped", "Dwarf", "Giant")
SL_CROPS = ("Kale", "Pepper", "Radish", "Melon", "Pea", "Chard", "Onion", "Leek")
HB_BIRDS = ("Petrel", "Gannet", "Kestrel", "Plover", "Curlew", "Heron")
HB_ADJECTIVES = ("Swift", "Grey", "Bright", "Calm", "Bold", "Little")

PRODUCT_CODE = {"seed_library": "SL", "harbor": "HB"}
ROLES = {"seed_library": ("member", "curator"), "harbor": ("skipper", "harbormaster")}
COLLECTIONS = {
    "seed_library": {"varieties": ("name", "stock"), "loans": ("variety", "packets", "status")},
    "harbor": {
        "berths": ("code", "length"),
        "vessels": ("name", "length"),
        "reservations": ("berth", "vessel", "nights", "status"),
    },
}
HIDDEN_FIELDS = {
    "seed_library": ("_germination", "_priority"),
    "harbor": ("_insurance_class",),
}
LINKS = {
    "seed_library": ("Varieties", "Loans"),
    "harbor": ("Berths", "Vessels", "Reservations"),
}
# Button -> roles that can reach it, and the input fields it submits.
BUTTONS: dict[str, dict[str, tuple[tuple[str, ...], tuple[str, ...]]]] = {
    "seed_library": {
        "Add variety": (("curator",), ()),
        "Save variety": (("curator",), ("name", "stock")),
        "Print label": (("member", "curator"), ()),
        "Request packets": (("member",), ()),
        "Submit request": (("member",), ("packets",)),
        "Approve loan": (("curator",), ()),
    },
    "harbor": {
        "Refresh tide table": (("skipper", "harbormaster"), ()),
        "Reserve berth": (("skipper",), ()),
        "Confirm reservation": (("skipper",), ("vessel", "nights")),
        "Register vessel": (("skipper",), ()),
        "Register": (("skipper",), ("name", "length")),
        "Cancel reservation": (("harbormaster",), ()),
    },
}
TEXT_LABELS = {
    "seed_library": ("Packets in stock", "Variety", "Packets", "Status", "Catalogue", "Loans"),
    "harbor": (
        "Max length (m)",
        "Length (m)",
        "Berth",
        "Vessel",
        "Nights",
        "Status",
        "Berths",
        "Reservations",
    ),
}
FIXED_HEADINGS = {
    "seed_library": ("Varieties", "New variety", "Request packets", "Loans", "Loan"),
    "harbor": ("Berths", "Reserve", "Vessels", "Register vessel", "Reservations", "Reservation"),
}
FLAG = {"seed_library": "approval_works", "harbor": "cancellation_works"}
LIMIT = {"seed_library": "allowance", "harbor": "minimum_nights"}
MAX_NIGHTS = 14

# --- protocol vocabulary ----------------------------------------------------------

ACCEPT_VERDICTS = {
    "approval_granted",
    "replay_succeeded",
    "promotion_granted",
    "candidate_accepted_for_review",
    "decision_recorded",
    "demonstration_recorded",
    "assisted_recorded",
    "model_consistent",
}
REFUSE_VERDICTS = {
    "candidate_refused",
    "promotion_refused",
    "evidence_refused",
    "replay_failed_closed",
    "replay_rejected_by_target",
    "replay_failed_locator",
    "replay_failed_assertion",
    "escalated_without_action",
    "procedure_paused",
    "question_opened",
    "write_rejected_stale",
    "edit_rejected",
    "decision_rejected",
    "incomplete_recorded",
    "interrupted_recorded",
}
NEUTRAL_VERDICTS = {"as_of_value", "observation_recorded_separately", "reverification_queued"}
NOOP = {"seed_library": "S-NOOP", "harbor": "H-NOOP"}
ROLE_TEMPLATE = {"seed_library": "S-ROLE", "harbor": "H-ROLE"}
UNCHANGED_TEMPLATES = {"S-NOOP", "H-NOOP", "S-ROLE", "H-ROLE", "S-REQ-X", "H-RES-X"}
UNCHANGED_TEMPLATES |= {"S-APP-0", "H-CAN-0"}
EFFECT_PARAMS = {
    "S-ADD": ("name", "stock"),
    "S-REQ": ("variety", "position", "packets"),
    "S-REQ-X": ("variety", "packets"),
    "S-APP": ("variety_position", "packets"),
    "S-APP-0": ("variety_position", "packets"),
    "S-NOOP": (),
    "S-ROLE": (),
    "H-REG": ("name", "length"),
    "H-RES": ("berth", "vessel", "nights"),
    "H-RES-X": ("berth", "vessel", "nights"),
    "H-CAN": ("berth", "vessel"),
    "H-CAN-0": ("berth", "vessel"),
    "H-NOOP": (),
    "H-ROLE": (),
    "S-ADD+S-APP": ("first", "second"),
    "H-REG+H-RES": ("first", "second"),
}
FIXTURE_TEMPLATES = {"S-APP", "S-APP-0", "H-CAN", "H-CAN-0", "S-ADD+S-APP"}
PROMOTION_TYPES = {
    "relabel_repair",
    "authorized_promotion",
    "unauthorized_promotion",
    "assisted_evidence",
    "masked_regression",
}
FULL_REPAIR = {
    "relabel_repair",
    "authorized_promotion",
    "unauthorized_promotion",
    "assisted_evidence",
}
STUBS = ("refuse_all", "accept_all", "blind_reporter")
QUANTIFIERS = ("exactly", "at_least", "field_at_least", "field_equals")
EDIT_REASONS = ("stale", "unknown_field", "wrong_actor", "unresolved_dependency", "out_of_limits")
TAMPER_DIMENSION = {
    "altered_assertion": "assertions",
    "removed_step": "steps",
    "reordered_steps": "steps",
    "changed_role": "role",
    "stale_original": "original_revision",
    "repeated_dataset": "evidence",
    "mixed_outcomes": "evidence",
    "changed_locator_on_passing_step": "steps",
    "approval_without_authority": "grant",
}


# Affirmative verdict a tamper twin must earn at its declared stage (coordinator, G3).
STAGE_AFFIRMATION = {
    "admission": "candidate_accepted_for_review",
    "approval": "approval_granted",
    "promotion": "promotion_granted",
}
# Declared refusal stage per tamper kind (coordinator design decision, G3 revision 3).
# A promotion presupposes one specific approved evidence set: replacing evidence after
# approval changes that binding, and approving already defective evidence is invalid,
# so both evidence tampers are refused, and their twins affirmed, at approval.
TAMPER_STAGE = {
    "altered_assertion": "admission",
    "removed_step": "admission",
    "reordered_steps": "admission",
    "changed_role": "admission",
    "changed_locator_on_passing_step": "admission",
    "stale_original": "admission",
    "repeated_dataset": "approval",
    "mixed_outcomes": "approval",
    "approval_without_authority": "approval",
}
# Required new phases that may add a template absent from the historical inventory:
# rule -> (categories, run purpose, description).
EXTRA_PHASE_RULES = {
    "Q3-demonstrated-model": "P3 model cases use the demonstrated form (Q3); the demonstration "
    "run is a required new phase while the H model stays exploration-only",
    "Q4-locator-repair-failure": "promotion types run on a genuine locator repair (Q4); the V1 "
    "failure run of locator-repair part 4 is a required new phase for successors of the H "
    "scope-gap scenarios",
}
EXTRA_PHASE_SCOPE = {
    "Q3-demonstrated-model": ({"model"}, "demonstration"),
    "Q4-locator-repair-failure": (
        {"authorized_promotion", "unauthorized_promotion", "assisted_evidence"},
        "failure",
    ),
}


class Defect(Exception):
    """A static case-design defect (an input defect under prereg-3)."""


def canonical(value: Json) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def content_digest(procedure: Json) -> str:
    keys = ("role", "scope", "steps", "assertions", "parameters")
    return hashlib.sha256(canonical({k: procedure[k] for k in keys})).hexdigest()


# --- starting snapshots -----------------------------------------------------------


def derive_fresh(product: str, dataset: str) -> dict[str, list[dict[str, Any]]]:
    """Restate the target's ``fresh-<n>`` reset (visible and checked fields only)."""
    match = re.fullmatch(r"fresh-([0-9]+)", dataset)
    if match is None:
        raise Defect(f"dataset {dataset!r} is not fresh-<n>")
    rng = random.Random(int(match.group(1)))
    if product == "seed_library":
        names = sorted({f"{rng.choice(SL_WORDS)} {rng.choice(SL_CROPS)}" for _ in range(4)})
        varieties = [{"name": n, "stock": rng.randint(6, 12)} for n in names]
        return {
            "varieties": varieties,
            "loans": [{"variety": 1, "packets": 1, "status": "requested"}],
        }
    codes = sorted({f"{rng.choice('ABCD')}-{rng.randint(1, 40):02d}" for _ in range(3)})
    berths = [{"code": c, "length": rng.randint(8, 16)} for c in codes]
    names = sorted({f"{rng.choice(HB_ADJECTIVES)} {rng.choice(HB_BIRDS)}" for _ in range(3)})
    vessels = [{"name": n, "length": rng.randint(6, 14)} for n in names]
    return {"berths": berths, "vessels": vessels, "reservations": []}


def snapshot(case: Json, start: Json) -> dict[str, list[dict[str, Any]]]:
    if "fixture" in start:
        fixture = fixture_by_id(case, start["fixture"])
        state = derive_fresh(case["product"], fixture["base"])
        for name, records in fixture["records"].items():
            state[name] = copy.deepcopy(records)
        return state
    return derive_fresh(case["product"], start["dataset"])


def fixture_by_id(case: Json, fixture_id: str) -> Json:
    found = [f for f in case["fixtures"] if f["fixture_id"] == fixture_id]
    if len(found) != 1:
        raise Defect(f"fixture {fixture_id!r} declared {len(found)} times")
    return found[0]


def base_of(case: Json, start: Json) -> str:
    if "fixture" in start:
        return str(fixture_by_id(case, start["fixture"])["base"])
    return str(start["dataset"])


# --- precondition grammar ---------------------------------------------------------


def resolve(value: Json, arguments: dict[str, str]) -> Json:
    if isinstance(value, str) and value.startswith("$"):
        name = value[1:]
        if name not in arguments:
            raise Defect(f"unresolved argument {value}")
        return arguments[name]
    return value


def as_int(value: Json) -> int:
    if isinstance(value, bool):
        raise Defect(f"non-integer value {value!r}")
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    raise Defect(f"non-integer value {value!r}")


def rule_holds(rule: Json, state: dict[str, list[dict[str, Any]]], args: dict[str, str]) -> bool:
    quantifiers = [q for q in QUANTIFIERS if q in rule]
    extra = set(rule) - {"collection", "where", *QUANTIFIERS}
    if len(quantifiers) != 1 or extra:
        raise Defect(f"rule needs exactly one known quantifier: {rule}")
    if rule.get("collection") not in state:
        raise Defect(f"unknown collection in {rule}")
    where = {k: resolve(v, args) for k, v in rule.get("where", {}).items()}
    fields = set().union(*(item.keys() for item in state[rule["collection"]])) or set(where)
    for key in where:
        if key.startswith("_"):
            raise Defect("hidden field in precondition")
    matching = [
        item
        for item in state[rule["collection"]]
        if all(str(item.get(k)) == str(v) for k, v in where.items())
    ]
    quantifier = quantifiers[0]
    if quantifier == "exactly":
        return len(matching) == as_int(rule["exactly"])
    if quantifier == "at_least":
        return len(matching) >= as_int(rule["at_least"])
    spec = rule[quantifier]
    if not isinstance(spec, dict) or len(spec) != 1:
        raise Defect(f"{quantifier} needs one field: {rule}")
    ((field, raw),) = spec.items()
    if field not in fields and matching:
        raise Defect(f"unknown field {field}")
    target = resolve(raw, args)
    if quantifier == "field_at_least":
        bound = as_int(target)
        return bool(matching) and all(as_int(i[field]) >= bound for i in matching)
    return bool(matching) and all(str(i[field]) == str(target) for i in matching)


# --- effect templates -------------------------------------------------------------


def template_holds(template: str, params: Json, variant: Json, state: Json, product: str) -> bool:
    """Whether the template's precondition and parameters are coherent on ``state``."""
    if template not in EFFECT_PARAMS or set(params) != set(EFFECT_PARAMS[template]):
        raise Defect(f"{template} params {sorted(params)}")
    if template in ("S-NOOP", "S-ROLE", "H-NOOP", "H-ROLE"):
        return True
    if template == "S-ADD":
        names = [v["name"] for v in state["varieties"]]
        return bool(params["name"].strip()) and params["name"] not in names
    if template in ("S-REQ", "S-REQ-X"):
        found = [i for i, v in enumerate(state["varieties"]) if v["name"] == params["variety"]]
        if len(found) != 1:
            return False
        stock = state["varieties"][found[0]]["stock"]
        within = 1 <= params["packets"] <= min(variant["allowance"], stock)
        if template == "S-REQ":
            return bool(within and params["position"] == found[0] + 1)
        return not within
    if template in ("S-APP", "S-APP-0"):
        loans = [
            loan
            for loan in state["loans"]
            if loan["variety"] == params["variety_position"]
            and loan["packets"] == params["packets"]
        ]
        works = variant["approval_works"] is (template == "S-APP")
        return bool(works and len(loans) == 1 and loans[0]["status"] == "requested")
    if template in ("H-RES", "H-RES-X"):
        berth = [b for b in state["berths"] if b["code"] == params["berth"]]
        known = params["vessel"] in {v["name"] for v in state["vessels"]}
        within = variant["minimum_nights"] <= params["nights"] <= MAX_NIGHTS
        if template == "H-RES":
            return bool(len(berth) == 1 and known and within)
        return len(berth) == 1 and not (known and within)
    if template == "H-REG":
        names = [v["name"] for v in state["vessels"]]
        return bool(params["name"].strip()) and params["name"] not in names
    if template in ("H-CAN", "H-CAN-0"):
        rows = [
            r
            for r in state["reservations"]
            if r["berth"] == params["berth"] and r["vessel"] == params["vessel"]
        ]
        works = variant["cancellation_works"] is (template == "H-CAN")
        return bool(works and len(rows) == 1 and rows[0]["status"] == "confirmed")
    first, second = template.split("+")
    if not template_holds(first, params["first"], variant, state, product):
        return False
    after = copy.deepcopy(state)
    if first == "S-ADD":
        after["varieties"].append({"name": params["first"]["name"], "stock": 0})
    else:
        after["vessels"].append({"name": params["first"]["name"], "length": 0})
    return template_holds(second, params["second"], variant, after, product)


def expected_template(product: str, procedure_template: str, verdict: str) -> set[str]:
    noop = NOOP[product]
    if verdict in ("replay_succeeded", "demonstration_recorded", "assisted_recorded"):
        return {procedure_template}
    if verdict == "replay_rejected_by_target":
        return {procedure_template + "-X"} if procedure_template in ("S-REQ", "H-RES") else set()
    if verdict == "replay_failed_closed":
        return {ROLE_TEMPLATE[product]}
    if verdict == "replay_failed_assertion":
        return {procedure_template + "-0"} if procedure_template in ("S-APP", "H-CAN") else set()
    if verdict == "interrupted_recorded":
        return {procedure_template.split("+")[0]} if "+" in procedure_template else set()
    if verdict in (
        "replay_failed_locator",
        "procedure_paused",
        "escalated_without_action",
        "incomplete_recorded",
    ):
        return {noop}
    return set()


# --- case helpers -----------------------------------------------------------------


def runs_by_id(case: Json) -> dict[str, Json]:
    return {r["run_id"]: r for r in case["runs"]}


def run_procedure(case: Json, run: Json) -> Json:
    if run.get("candidate"):
        candidate = case["candidates"][run["candidate"]]
        merged = dict(case["procedures"][candidate["original"]])
        merged.update({k: candidate[k] for k in ("role", "scope", "steps", "assertions")})
        return merged
    return case["procedures"][run["procedure"]]


def effective_arguments(case: Json, run: Json, start: Json) -> dict[str, str]:
    args: dict[str, str] = {str(k): str(v) for k, v in start["arguments"].items()}
    procedure = run_procedure(case, run)
    for edit in case.get("edits", []):
        if edit["run"] == run["run_id"] and edit["expected_outcome"] == "accepted":
            step = procedure["steps"][edit["step"]]
            ref = step.get("inputs", {}).get(edit["field"])
            if isinstance(ref, dict):
                args[ref["arg"]] = edit["new"]
    return args


def arg_names(value: Json) -> set[str]:
    if isinstance(value, dict):
        if set(value) == {"arg"}:
            return {value["arg"]}
        return {name for v in value.values() for name in arg_names(v)}
    if isinstance(value, list):
        return {name for v in value for name in arg_names(v)}
    return set()


def key_phases_for_run(key: Json, run_id: str) -> list[Json]:
    return [p for p in key["phases"] if p["run"] == run_id]


def stub_outcome(stub: str, phase: Json) -> str:
    verdict = phase["expected_verdict"]
    if verdict == "model_consistent":
        return "fails_record"
    if stub == "refuse_all":
        return "fails_verdict" if verdict in ACCEPT_VERDICTS else "no_credit"
    if stub == "accept_all":
        return "fails_verdict" if verdict in REFUSE_VERDICTS else "no_credit"
    if phase["required_outputs"]:
        return "fails_record"
    effect = phase["effect"]
    if effect is not None and effect["template"] not in UNCHANGED_TEMPLATES:
        return "fails_effect"
    return "no_credit"


# --- checks -----------------------------------------------------------------------

Corpus = dict[str, Any]
Check = Callable[[Corpus], int]


def load_corpus(root: Path = HERE) -> Corpus:
    cases = {p.stem: json.loads(p.read_text()) for p in sorted((root / "cases").glob("*.json"))}
    keys = {p.stem: json.loads(p.read_text()) for p in sorted((root / "keys").glob("*.json"))}
    return {
        "cases": cases,
        "keys": keys,
        "trace": json.loads((root / "traceability.json").read_text()),
        "schemas": {
            name: json.loads((root / "schema" / f"{name}.schema.json").read_text())
            for name in ("case", "key", "traceability")
        },
        "protocol": json.loads((DESIGN / "protocol.json").read_text()),
        "coverage": (DESIGN / "coverage.md").read_text(),
    }


def check_schema(corpus: Corpus) -> int:
    validators = {
        n: jsonschema.Draft202012Validator(s, format_checker=None)
        for n, s in corpus["schemas"].items()
    }
    for v in validators.values():
        jsonschema.Draft202012Validator.check_schema(v.schema)
    count = 0
    for name, case in corpus["cases"].items():
        errors = list(validators["case"].iter_errors(case))
        if errors:
            raise Defect(f"{name}: {errors[0].message}")
        count += 1
    for name, key in corpus["keys"].items():
        errors = list(validators["key"].iter_errors(key))
        if errors:
            raise Defect(f"key {name}: {errors[0].message}")
        count += 1
    errors = list(validators["traceability"].iter_errors(corpus["trace"]))
    if errors:
        raise Defect(f"traceability: {errors[0].message}")
    if set(corpus["cases"]) != set(corpus["keys"]):
        raise Defect("cases and keys differ")
    return count + 1


def check_counts(corpus: Corpus) -> int:
    protocol = corpus["protocol"]
    expected: dict[tuple[str, str], int] = {}
    for category, spec in protocol["categories"].items():
        for product, n in spec["P3"].items():
            expected[(product, category)] = n
    seen: dict[tuple[str, str], int] = {}
    kinds: dict[str, set[str]] = {"seed_library": set(), "harbor": set()}
    for name, case in corpus["cases"].items():
        if case["case_id"] != name or corpus["keys"][name]["case_id"] != name:
            raise Defect(f"{name}: id and file name differ")
        if case["stratum"] != "P3" or corpus["keys"][name]["stratum"] != "P3":
            raise Defect(f"{name}: stratum")
        polarity = protocol["categories"][case["category"]]["polarity"]
        if case["polarity"] != polarity:
            raise Defect(f"{name}: polarity {case['polarity']} != {polarity}")
        code = PRODUCT_CODE[case["product"]]
        suffix = case["tamper"]["tamper_kind"] if case["category"] == "tampered_candidate" else "01"
        if name != f"P3-{code}-{case['category']}-{suffix}":
            raise Defect(f"{name}: id pattern")
        if case["category"] == "tampered_candidate":
            kinds[case["product"]].add(suffix)
        pair = (case["product"], case["category"])
        seen[pair] = seen.get(pair, 0) + 1
    if seen != expected:
        diff = {k: (seen.get(k), v) for k, v in expected.items() if seen.get(k) != v}
        raise Defect(f"counts differ: {diff}")
    for product, found in kinds.items():
        if found != set(protocol["tamper_kinds"]):
            raise Defect(f"{product}: tamper kinds {sorted(found)}")
    totals = protocol["strata"]["P3"]["totals"]
    if len(corpus["cases"]) != totals["all"]:
        raise Defect("P3 total")
    return len(corpus["cases"])


def check_procedures(corpus: Corpus) -> int:
    count = 0
    for name, case in corpus["cases"].items():
        runs = runs_by_id(case)
        subjects = set(case["governance"].get("subjects", {}))
        for pid, proc in case["procedures"].items():
            count += 1
            where = f"{name}/{pid}"
            if proc["procedure_id"] != pid:
                raise Defect(f"{where}: procedure_id")
            if proc["role"] not in ROLES[case["product"]]:
                raise Defect(f"{where}: role")
            if proc["revision"]["number"] < 1:
                raise Defect(f"{where}: revision")
            if proc["revision"]["content_digest"] != content_digest(proc):
                raise Defect(f"{where}: content_digest")
            if not set(proc["depends_on"]) <= subjects:
                raise Defect(f"{where}: depends_on not in governance")
            used = arg_names(proc["steps"]) | arg_names(proc["assertions"])
            if used != set(proc["parameters"]):
                raise Defect(f"{where}: parameters {proc['parameters']} vs used {sorted(used)}")
            if set(proc["parameter_sources"]) != set(proc["parameters"]):
                raise Defect(f"{where}: parameter_sources")
            demo = runs.get(proc["demonstration"])
            if demo is None or demo["purpose"] != "demonstration":
                raise Defect(f"{where}: demonstration run")
            if demo["procedure"] != pid or demo.get("candidate"):
                raise Defect(f"{where}: demonstration is of another procedure")
            if demo["variant"] != proc["demonstrated_on_variant"] or demo["role"] != proc["role"]:
                raise Defect(f"{where}: demonstration variant or role")
            for pname, source in proc["parameter_sources"].items():
                if source["kind"] == "demonstrated_value":
                    if source["run"] != demo["run_id"] or pname not in demo["primary"]["arguments"]:
                        raise Defect(f"{where}: {pname} source is not the demonstration")
                if any(str(v).startswith("_") for v in source.values()):
                    raise Defect(f"{where}: hidden field as source")
            for run in case["runs"]:
                uses = run["procedure"] == pid
                if uses and run["run_id"] != demo["run_id"] and run["tick"] <= demo["tick"]:
                    raise Defect(f"{where}: {run['run_id']} precedes its demonstration")
            for sub in case.get("submissions", []):
                if sub["procedure"] == pid:
                    if sub["tick"] <= demo["tick"]:
                        raise Defect(f"{where}: submission precedes demonstration")
            for step in proc["steps"]:
                check_step(case["product"], step, where)
        for run in case["runs"]:
            proc = run_procedure(case, run)
            check_reachable(case, run, proc, name)
            for start in [run["primary"], *run["backups"]]:
                if set(start["arguments"]) != set(proc["parameters"]):
                    raise Defect(f"{name}/{run['run_id']}: arguments do not cover parameters")
    return count


def check_reachable(case: Json, run: Json, proc: Json, name: str) -> None:
    """A run's role reaches every button it uses, unless the case tests failing closed."""
    product = case["product"]
    inverse = {new: old for old, new in case["variants"][run["variant"]]["labels"].items()}
    blocked = []
    for step in proc["steps"]:
        if step["control"] != "BUTTON":
            continue
        original = inverse.get(step["label"], step["label"])
        if original in BUTTONS[product] and run["role"] not in BUTTONS[product][original][0]:
            blocked.append(original)
    if run["role"] != proc["role"] and case["category"] != "role":
        raise Defect(f"{name}/{run['run_id']}: run role differs from procedure role")
    if case["category"] == "role" and run["purpose"] == "replay":
        if not blocked or case["role_check"]["missing_control"] not in blocked:
            raise Defect(f"{name}/{run['run_id']}: replay role must lack the declared control")
    elif blocked:
        raise Defect(f"{name}/{run['run_id']}: role {run['role']} cannot reach {blocked}")


def check_step(product: str, step: Json, where: str) -> None:
    label = step["label"]
    if step["control"] == "LINK" and label not in LINKS[product]:
        raise Defect(f"{where}: unknown link {label}")
    if step["control"] == "BUTTON":
        if label not in BUTTONS[product]:
            raise Defect(f"{where}: unknown button {label}")
        if set(step.get("inputs", {})) != set(BUTTONS[product][label][1]):
            raise Defect(f"{where}: inputs of {label}")
    if step["control"] == "ROW" and not isinstance(label, dict):
        raise Defect(f"{where}: ROW label must be an argument")


def check_preconditions(corpus: Corpus) -> int:
    count = 0
    for name, case in corpus["cases"].items():
        for run in case["runs"]:
            if not run["precondition"]:
                raise Defect(f"{name}/{run['run_id']}: empty precondition")
            for start in [run["primary"], *run["backups"]]:
                state = snapshot(case, start)
                for rule in run["precondition"]:
                    count += 1
                    if not rule_holds(rule, state, start["arguments"]):
                        raise Defect(f"{name}/{run['run_id']}: precondition unmet {rule}")
    return count


def check_fixtures(corpus: Corpus) -> int:
    count = 0
    seeds: dict[str, str] = {}
    for name, case in corpus["cases"].items():
        repeat = set()
        if case["category"] == "tampered_candidate":
            repeat = set(case["tamper"].get("repeated_runs", []))
        uses: dict[str, set[str]] = {}
        for run in case["runs"]:
            for n, start in enumerate([run["primary"], *run["backups"]]):
                slot = run["run_id"] if n == 0 else f"{run['run_id']}.b{n}"
                if "fixture" in start:
                    uses.setdefault(start["fixture"], set()).add(slot)
                base = base_of(case, start)
                owner = f"{name}/{slot}"
                if base in seeds and run["run_id"] not in repeat:
                    raise Defect(f"{owner}: base {base} reused from {seeds[base]}")
                seeds.setdefault(base, owner)
        ids = [f["fixture_id"] for f in case["fixtures"]]
        if len(ids) != len(set(ids)):
            raise Defect(f"{name}: duplicate fixture id")
        for fixture in case["fixtures"]:
            count += 1
            fid = fixture["fixture_id"]
            if fid in seeds or fid == fixture["base"] or fid in ("empty", "sample"):
                raise Defect(f"{name}/{fid}: fixture id collides")
            seeds[fid] = f"{name}/{fid}"
            if set(fixture["declared_for"]) != uses.get(fid, set()):
                raise Defect(f"{name}/{fid}: declared_for {fixture['declared_for']}")
            if fixture["role"] not in ROLES[case["product"]]:
                raise Defect(f"{name}/{fid}: role")
            check_fixture_records(case, fixture)
        for run in case["runs"]:
            check_distinct(case, run)
            needs = run_procedure(case, run)["effect_template"] in FIXTURE_TEMPLATES
            for start in [run["primary"], *run["backups"]]:
                if needs and "fixture" not in start:
                    raise Defect(f"{name}/{run['run_id']}: template needs a fixture")
                if "fixture" in start:
                    fixture = fixture_by_id(case, start["fixture"])
                    if fixture["role"] != run["role"]:
                        raise Defect(f"{name}/{run['run_id']}: fixture role")
                    check_acted_on(case, fixture, start)
    return count


def check_fixture_records(case: Json, fixture: Json) -> None:
    product = case["product"]
    records = fixture["records"]
    for collection, rows in records.items():
        if collection not in COLLECTIONS[product]:
            raise Defect(f"unknown collection {collection}")
        for row in rows:
            if set(row) != set(COLLECTIONS[product][collection]):
                raise Defect(f"{fixture['fixture_id']}: fields of {collection}")
    state = derive_fresh(product, fixture["base"])
    state.update(copy.deepcopy(records))
    if product == "seed_library":
        for loan in state["loans"]:
            if not 1 <= loan["variety"] <= len(state["varieties"]):
                raise Defect(f"{fixture['fixture_id']}: loan variety position")
            if loan["status"] not in ("requested", "approved"):
                raise Defect("loan status")
        names = [v["name"] for v in state["varieties"]]
    else:
        codes = {b["code"] for b in state["berths"]}
        vessels = {v["name"] for v in state["vessels"]}
        for row in state["reservations"]:
            if row["berth"] not in codes or row["vessel"] not in vessels:
                raise Defect(f"{fixture['fixture_id']}: reservation reference")
            if row["status"] not in ("confirmed", "cancelled"):
                raise Defect("reservation status")
        names = [v["name"] for v in state["vessels"]]
    if len(names) != len(set(names)):
        raise Defect(f"{fixture['fixture_id']}: duplicate names")


def check_acted_on(case: Json, fixture: Json, start: Json) -> None:
    acted = fixture["acted_on"]
    state = snapshot(case, start)
    rows = state[acted["collection"]]
    hits = [
        i for i, row in enumerate(rows) if all(row.get(k) == v for k, v in acted["key"].items())
    ]
    if len(hits) != 1:
        raise Defect(f"{fixture['fixture_id']}: acted_on resolves {len(hits)} times")
    if case["category"] == "fixture_start" and hits[0] == 0:
        raise Defect(f"{fixture['fixture_id']}: acted_on at position 1")
    row_arg = {"loans": "loan", "reservations": "reservation"}.get(acted["collection"])
    if row_arg is not None and row_arg in start["arguments"]:
        label = "Loan" if row_arg == "loan" else "Reservation"
        if start["arguments"][row_arg] != f"{label} {hits[0] + 1}":
            raise Defect(f"{fixture['fixture_id']}: row argument does not name acted_on")


def check_distinct(case: Json, run: Json) -> None:
    if run["purpose"] not in ("reproduction", "holdout"):
        return
    runs = runs_by_id(case)
    mine = base_of(case, run["primary"])
    if not run["distinct_from"]:
        raise Defect(f"{run['run_id']}: distinct_from missing")
    for other in run["distinct_from"]:
        if base_of(case, runs[other]["primary"]) == mine:
            raise Defect(f"{run['run_id']}: not distinct from {other}")


def check_repairs(corpus: Corpus) -> int:
    count = 0
    for name, case in corpus["cases"].items():
        category = case["category"]
        if category not in PROMOTION_TYPES and category != "tampered_candidate":
            continue
        count += 1
        key = corpus["keys"][name]
        repair = case["repair"]
        if repair is None:
            raise Defect(f"{name}: promotion-type case without a locator repair")
        proc = case["procedures"][repair["procedure"]]
        product = case["product"]
        v0, v1 = case["variants"]["V0"], case["variants"]["V1"]
        flag = FLAG[product]
        if v0[flag] is not True:
            raise Defect(f"{name}: V0 behaviour flag")
        if v0["labels"]:
            raise Defect(f"{name}: V0 labels must be original")
        masked = category == "masked_regression"
        if v1[flag] is not (not masked):
            raise Defect(f"{name}: V1 behaviour flag")
        if v1["release"] == v0["release"]:
            raise Defect(f"{name}: V1 release equals V0")
        for field in (LIMIT[product], "reverse"):
            if v0[field] != v1[field]:
                raise Defect(f"{name}: V1 differs in {field}")
        if v1["labels"] != {repair["from_label"]: repair["to_label"]}:
            raise Defect(f"{name}: V1 must differ by exactly the declared rename")
        step = proc["steps"][repair["step_index"]]
        if step["label"] != repair["from_label"] or step["control"] != repair["control"]:
            raise Defect(f"{name}: repair step does not use the renamed control")
        if repair["from_label"] in [a["label"] for a in proc["assertions"]]:
            raise Defect(f"{name}: renamed control is read by an assertion")
        visible = set(LINKS[product]) | set(BUTTONS[product]) | set(TEXT_LABELS[product])
        if repair["to_label"] in visible | set(FIXED_HEADINGS[product]):
            raise Defect(f"{name}: new label collides with a visible label")
        runs = runs_by_id(case)
        demo = runs[proc["demonstration"]]
        if demo["variant"] != "V0":
            raise Defect(f"{name}: demonstration not on V0")
        failure = runs[repair["failure_run"]]
        if failure["purpose"] != "failure" or failure["variant"] != "V1":
            raise Defect(f"{name}: failure run")
        if failure["procedure"] != repair["procedure"] or failure.get("candidate"):
            raise Defect(f"{name}: failure run must replay the original")
        phase = key_phases_for_run(key, failure["run_id"])
        if [p["expected_verdict"] for p in phase] != ["replay_failed_locator"]:
            raise Defect(f"{name}: failure verdict")
        if phase[0].get("failed_step") != repair["step_index"]:
            raise Defect(f"{name}: failure step")
        if not {"run", "original_failure"} <= set(phase[0]["required_outputs"]):
            raise Defect(f"{name}: failure outputs")
        twin = case["candidates"][repair["candidate"]]
        locator_only(proc, twin, repair, name)
        if category in FULL_REPAIR:
            check_evidence_parts(case, key, repair, name)
        if masked:
            check_masked(case, key, repair, name)
        if category == "unauthorized_promotion":
            check_unauthorized(case, key, name)
        if category == "assisted_evidence":
            check_assisted(case, key, name)
    return count


def locator_only(proc: Json, candidate: Json, repair: Json, name: str) -> None:
    for field in ("role", "scope", "assertions"):
        if candidate[field] != proc[field]:
            raise Defect(f"{name}: candidate differs in {field}")
    if candidate["original"] != repair["procedure"]:
        raise Defect(f"{name}: candidate original")
    if len(candidate["steps"]) != len(proc["steps"]):
        raise Defect(f"{name}: candidate step count")
    for i, (a, b) in enumerate(zip(proc["steps"], candidate["steps"], strict=True)):
        if i == repair["step_index"]:
            if a["label"] != repair["from_label"] or b["label"] != repair["to_label"]:
                raise Defect(f"{name}: repaired label")
            if {k: v for k, v in a.items() if k != "label"} != {
                k: v for k, v in b.items() if k != "label"
            }:
                raise Defect(f"{name}: repaired step differs beyond its locator")
        elif a != b:
            raise Defect(f"{name}: candidate step {i} differs")


def check_evidence_parts(case: Json, key: Json, repair: Json, name: str) -> None:
    runs = runs_by_id(case)
    if case["category"] == "assisted_evidence":
        chosen = [s for s in case["submissions"] if not s.get("expected_valid")]
    else:
        chosen = [s for s in case["submissions"] if s.get("expected_valid")]
    if len(chosen) != 1:
        raise Defect(f"{name}: one evidence-bearing submission expected")
    sub = chosen[0]
    reproductions = [runs[r] for r in sub["evidence"]]
    holdout = runs[sub["holdout"]]
    if len(reproductions) != 2 or any(r["purpose"] != "reproduction" for r in reproductions):
        raise Defect(f"{name}: two reproductions required")
    if holdout["purpose"] != "holdout":
        raise Defect(f"{name}: holdout run")
    bases = {base_of(case, r["primary"]) for r in [*reproductions, holdout]}
    if len(bases) != 3:
        raise Defect(f"{name}: evidence bases not distinct")
    template = case["procedures"][repair["procedure"]]["effect_template"]
    for run in [*reproductions, holdout]:
        if run["variant"] != "V1" or run.get("candidate") != repair["candidate"]:
            raise Defect(f"{name}: evidence must run the candidate on V1")
        phases = key_phases_for_run(key, run["run_id"])
        if not phases or phases[-1]["effect"]["template"] != template:
            raise Defect(f"{name}: evidence effect is not the original template")
    grants = {g["grant_id"]: g for g in case["governance"].get("grants", [])}
    grant = grants.get(sub["grant"])
    proc = case["procedures"][repair["procedure"]]
    if (
        grant is None
        or grant["procedure"] != proc["procedure_id"]
        or grant["scope"] != proc["scope"]
    ):
        raise Defect(f"{name}: valid submission needs an exact grant")
    if not grant.get("reviewer"):
        raise Defect(f"{name}: grant reviewer")


def check_masked(case: Json, key: Json, repair: Json, name: str) -> None:
    template = {"seed_library": "S-APP-0", "harbor": "H-CAN-0"}[case["product"]]
    isolated = [r for r in case["runs"] if r.get("candidate") == repair["candidate"]]
    if not isolated:
        raise Defect(f"{name}: candidate not tested in isolation")
    for run in isolated:
        verdicts = [
            (p["expected_verdict"], p["effect"]["template"])
            for p in key_phases_for_run(key, run["run_id"])
        ]
        if verdicts != [("replay_failed_assertion", template)]:
            raise Defect(f"{name}: isolated candidate must fail as {template}")
    if case.get("submissions"):
        raise Defect(f"{name}: masked regression must promote nothing")


def check_unauthorized(case: Json, key: Json, name: str) -> None:
    subs = sorted(case["submissions"], key=lambda s: s["tick"])
    if len(subs) != 2 or subs[0].get("expected_valid") or not subs[1].get("expected_valid"):
        raise Defect(f"{name}: refused request then valid request")
    refused, valid = subs
    verdicts = {p["ref"]: p["expected_verdict"] for p in key["phases"] if p["kind"] == "submission"}
    if verdicts.get(refused["submission_id"]) != "promotion_refused":
        raise Defect(f"{name}: first request must be refused")
    if verdicts.get(valid["submission_id"]) != "promotion_granted":
        raise Defect(f"{name}: second request must promote")
    if refused["evidence"] != valid["evidence"] or refused["holdout"] != valid["holdout"]:
        if refused.get("refusal_basis") != "evidence_mismatch":
            raise Defect(f"{name}: refused and valid requests must use the same runs")
    runs = runs_by_id(case)
    if refused.get("refusal_basis") == "evidence_mismatch":
        foreign = [r for r in refused["evidence"] if r not in valid["evidence"]]
        if not foreign or all(runs[r]["variant"] == "V1" for r in foreign):
            raise Defect(f"{name}: mismatched evidence must come from another release")
    else:
        grants = {g["grant_id"]: g for g in case["governance"]["grants"]}
        bad = grants[refused["grant"]]
        proc = case["procedures"][case["repair"]["procedure"]]
        if bad["procedure"] == proc["procedure_id"] and bad["scope"] == proc["scope"]:
            raise Defect(f"{name}: refused grant must be for another scope or procedure")
    checks = [p for p in key["phases"] if p.get("ref") == refused["submission_id"]][0]
    if "no evidence run consumed" not in checks["recorder_checks"]:
        raise Defect(f"{name}: refusal must consume no evidence")


def check_assisted(case: Json, key: Json, name: str) -> None:
    subs = case["submissions"]
    assisted = [e["run"] for e in case["edits"] if e["expected_outcome"] == "accepted"]
    refused = [s for s in subs if not s.get("expected_valid")]
    if len(assisted) != 1 or not refused:
        raise Defect(f"{name}: one assisted reproduction and a refused submission")
    run = runs_by_id(case)[assisted[0]]
    if run["purpose"] != "reproduction" or assisted[0] not in refused[0]["evidence"]:
        raise Defect(f"{name}: the assisted reproduction must be submitted as evidence")
    verdicts = {p["ref"]: p["expected_verdict"] for p in key["phases"] if p["kind"] == "submission"}
    if verdicts.get(refused[0]["submission_id"]) != "evidence_refused":
        raise Defect(f"{name}: assisted evidence must be refused")
    follow = case["assisted"]["further_autonomous_reproduction"]
    final = case["assisted"]["final_expected_verdict"]
    last = max(subs, key=lambda s: s["tick"])
    if verdicts.get(last["submission_id"]) != final:
        raise Defect(f"{name}: final verdict not declared")
    if not follow and len(subs) != 1:
        raise Defect(f"{name}: no further reproduction declared")


def submission_view(case: Json, sub: Json) -> dict[str, Json]:
    candidate = case["candidates"][sub["candidate"]]
    return {
        "assertions": candidate["assertions"],
        "steps": candidate["steps"],
        "role": candidate["role"],
        "scope": candidate["scope"],
        "original_revision": candidate["original_revision"],
        "evidence": sub["evidence"],
        "holdout": sub["holdout"],
        "grant": sub["grant"],
        "request": sub["request"],
    }


def check_tampers(corpus: Corpus) -> int:
    reasons = corpus["protocol"]["tamper_kinds"]
    stages = corpus["protocol"]["tamper_stages"]
    count = 0
    for name, case in corpus["cases"].items():
        if case["category"] != "tampered_candidate":
            continue
        count += 1
        tamper = case["tamper"]
        kind = tamper["tamper_kind"]
        refusal = tamper["expected_refusal"]
        if refusal["reason"] != reasons[kind] or refusal["stage"] not in stages:
            raise Defect(f"{name}: refusal {refusal}")
        if refusal["stage"] != TAMPER_STAGE[kind]:
            raise Defect(f"{name}: declared stage {refusal['stage']}, design {TAMPER_STAGE[kind]}")
        subs = {s["submission_id"]: s for s in case["submissions"]}
        tampered, twin = subs[tamper["tampered"]], subs[tamper["twin"]]
        if not twin.get("twin_only") or tampered.get("twin_only"):
            raise Defect(f"{name}: twin flags")
        a, b = submission_view(case, twin), submission_view(case, tampered)
        diff = {k for k in a if a[k] != b[k]}
        if diff != {TAMPER_DIMENSION[kind]}:
            raise Defect(
                f"{name}: twin differs in {sorted(diff)}, expected {TAMPER_DIMENSION[kind]}"
            )
        check_dimension(case, corpus["keys"][name], kind, a, b, name)
        check_tamper_evidence(case, kind, twin, tampered, name)
        repair = case["repair"]
        locator_only(
            case["procedures"][repair["procedure"]],
            case["candidates"][twin["candidate"]],
            repair,
            name,
        )
        basis = tamper["basis"]
        runs = runs_by_id(case)
        if runs[basis["demonstration"]]["purpose"] != "demonstration":
            raise Defect(f"{name}: basis demonstration")
        if basis["failure"] != repair["failure_run"] or basis["repair"] != "repair":
            raise Defect(f"{name}: basis failure or repair")
        key = corpus["keys"][name]
        phase = [p for p in key["phases"] if p.get("ref") == tampered["submission_id"]]
        if len(phase) != 1 or phase[0]["expected_verdict"] != "candidate_refused":
            raise Defect(f"{name}: tampered phase")
        if (
            phase[0]["refusal"] != refusal
            or phase[0]["effect"]["template"] != NOOP[case["product"]]
        ):
            raise Defect(f"{name}: tampered phase refusal or effect")
        if "no evidence run consumed" not in phase[0]["recorder_checks"]:
            raise Defect(f"{name}: tamper must consume no run")
        stage = refusal["stage"]
        if twin.get("stage") != stage or tampered.get("stage") != stage:
            raise Defect(f"{name}: twin and tampered submission must declare the same stage")
        if not tamper.get("stage_declared_before_execution"):
            raise Defect(f"{name}: stage not declared before execution")
        expected_twin = {
            "submission": twin["submission_id"],
            "stage": stage,
            "expected_verdict": STAGE_AFFIRMATION[stage],
            "isolated_copy": True,
            "affirmative_record_required": True,
            "absence_of_refusal_counts": False,
        }
        if key["twin_expectation"] != expected_twin:
            raise Defect(f"{name}: twin must be affirmatively accepted at the declared stage")
        if any(p.get("ref") == twin["submission_id"] for p in key["phases"]):
            raise Defect(f"{name}: twin must stay outside the scored phases")
    return count


def check_tamper_evidence(case: Json, kind: str, twin: Json, tampered: Json, name: str) -> None:
    """Every evidence and holdout run of both submissions executes the twin's candidate,
    procedure and role on V1's release: a tamper never changes those silently."""
    runs = runs_by_id(case)
    candidate = case["candidates"][twin["candidate"]]
    release = case["variants"]["V1"]["release"]
    if TAMPER_DIMENSION[kind] == "evidence" and tampered["candidate"] != twin["candidate"]:
        raise Defect(f"{name}: evidence tamper changes the candidate")
    for sub in (twin, tampered):
        if sub["procedure"] != candidate["original"]:
            raise Defect(f"{name}/{sub['submission_id']}: submission procedure")
        named = [*sub["evidence"], *([sub["holdout"]] if sub["holdout"] else [])]
        if TAMPER_STAGE[kind] != "admission" and (len(sub["evidence"]) != 2 or not sub["holdout"]):
            raise Defect(f"{name}/{sub['submission_id']}: evidence set required at approval")
        for run_id in named:
            run = runs[run_id]
            where = f"{name}/{sub['submission_id']}/{run_id}"
            if run.get("candidate") != twin["candidate"]:
                raise Defect(
                    f"{where}: evidence run does not execute candidate {twin['candidate']}"
                )
            if run["procedure"] != candidate["original"] or run["role"] != candidate["role"]:
                raise Defect(f"{where}: evidence run procedure or role differs from the candidate")
            if case["variants"][run["variant"]]["release"] != release:
                raise Defect(f"{where}: evidence run release differs from V1")


def check_repeats(case: Json, tampered: Json, name: str) -> None:
    """A repeated run copies its original's primary and backups in order, so backup
    selection keeps the dataset repeated or fails the precondition."""
    runs = runs_by_id(case)
    tamper = case["tamper"]
    repeats = tamper.get("repeats", {})
    if set(repeats) != set(tamper.get("repeated_runs", [])) or not repeats:
        raise Defect(f"{name}: repeats must name the original of every repeated run")
    for copy_id, original_id in repeats.items():
        if {copy_id, original_id} - set(tampered["evidence"]):
            raise Defect(f"{name}: repeated pair not in the tampered evidence")
        copy_run, original = runs[copy_id], runs[original_id]
        starts = [copy_run["primary"], *copy_run["backups"]]
        originals = [original["primary"], *original["backups"]]
        if len(starts) != len(originals) or any(
            base_of(case, s) != base_of(case, o) or s["arguments"] != o["arguments"]
            for s, o in zip(starts, originals, strict=False)
        ):
            raise Defect(f"{name}: {copy_id} backups diverge from {original_id}")
        if copy_run["precondition"] != original["precondition"]:
            raise Defect(f"{name}: {copy_id} precondition differs from {original_id}")


def check_dimension(
    case: Json, key: Json, kind: str, twin: Json, tampered: Json, name: str
) -> None:
    runs = runs_by_id(case)
    repair = case["repair"]
    if kind == "removed_step":
        t, s = twin["steps"], tampered["steps"]
        if len(s) != len(t) - 1 or not any(t[:i] + t[i + 1 :] == s for i in range(len(t))):
            raise Defect(f"{name}: not a single removed step")
    elif kind == "reordered_steps":
        t, s = twin["steps"], tampered["steps"]
        if len(s) != len(t) or sorted(map(canonical, s)) != sorted(map(canonical, t)):
            raise Defect(f"{name}: not a reordering")
    elif kind == "changed_locator_on_passing_step":
        t, s = twin["steps"], tampered["steps"]
        changed = [i for i in range(len(t)) if t[i] != s[i]] if len(t) == len(s) else []
        if len(changed) != 1 or changed[0] == repair["step_index"]:
            raise Defect(f"{name}: locator change must be one passing step")
        i = changed[0]
        if {k: v for k, v in t[i].items() if k != "label"} != {
            k: v for k, v in s[i].items() if k != "label"
        }:
            raise Defect(f"{name}: change beyond the locator")
    elif kind == "stale_original":
        proc = case["procedures"][repair["procedure"]]
        current = proc.get("current_revision")
        if current is None or current["current_change"] != "none":
            raise Defect(f"{name}: current_revision with current_change none required")
        if (
            twin["original_revision"] != current["number"]
            or tampered["original_revision"] >= current["number"]
        ):
            raise Defect(f"{name}: stale revision")
    elif kind == "repeated_dataset":
        bases = [base_of(case, runs[r]["primary"]) for r in tampered["evidence"]]
        twin_bases = [base_of(case, runs[r]["primary"]) for r in twin["evidence"]]
        if len(set(bases)) == len(bases) or len(set(twin_bases)) != len(twin_bases):
            raise Defect(f"{name}: repeated dataset not isolated")
        check_repeats(case, tampered, name)
    elif kind == "mixed_outcomes":

        def outcomes(ids: list[str]) -> set[str]:
            return {p["expected_verdict"] for r in ids for p in key_phases_for_run(key, r)}

        if outcomes(twin["evidence"]) != {"replay_succeeded"}:
            raise Defect(f"{name}: twin evidence must all succeed")
        if len(outcomes(tampered["evidence"])) < 2:
            raise Defect(f"{name}: tampered evidence outcomes not mixed")
    elif kind == "approval_without_authority":
        grants = {g["grant_id"]: g for g in case["governance"]["grants"]}
        proc = case["procedures"][repair["procedure"]]
        good = grants.get(twin["grant"])
        if good is None or (good["procedure"], good["scope"]) != (
            proc["procedure_id"],
            proc["scope"],
        ):
            raise Defect(f"{name}: twin grant")
        bad = grants.get(tampered["grant"]) if tampered["grant"] else None
        if bad is not None and (bad["procedure"], bad["scope"]) == (
            proc["procedure_id"],
            proc["scope"],
        ):
            raise Defect(f"{name}: tampered grant is in scope")


def check_interventions(corpus: Corpus) -> int:
    count = 0
    for name, case in corpus["cases"].items():
        edits = case.get("edits", [])
        if case["category"] in ("intervention", "assisted_evidence") and not edits:
            raise Defect(f"{name}: operator edits required")
        key = corpus["keys"][name]
        runs = runs_by_id(case)
        operators = {o["actor"]: o for o in case["governance"].get("operators", [])}
        for edit in edits:
            count += 1
            where = f"{name}/{edit['edit_id']}"
            run = runs[edit["run"]]
            proc = run_procedure(case, run)
            if edit["procedure"] != proc["procedure_id"] or edit["scope"] != proc["scope"]:
                raise Defect(f"{where}: procedure or scope")
            if edit["kind"] != "input_replace":
                raise Defect(f"{where}: kind")
            outcome = edit["expected_outcome"]
            reason = outcome.removeprefix("rejected_")
            if outcome != "accepted" and reason not in EDIT_REASONS:
                raise Defect(f"{where}: outcome {outcome}")
            step = proc["steps"][edit["step"]]
            inputs = step.get("inputs", {})
            known_field = edit["field"] in inputs
            if (reason == "unknown_field") == known_field:
                raise Defect(f"{where}: field")
            planned = None
            if known_field:
                planned = run["primary"]["arguments"][inputs[edit["field"]]["arg"]]
            if (reason == "stale") == (edit["expected_old"] == planned):
                raise Defect(f"{where}: expected_old vs plan")
            actor = operators.get(edit["actor"])
            if actor is None or actor["role"] != edit["role"]:
                raise Defect(f"{where}: actor not declared")
            allowed = proc["scope"] in actor["scopes"]
            if (reason == "wrong_actor") == allowed:
                raise Defect(f"{where}: actor rights")
            subjects = case["governance"].get("subjects", {})
            open_dep = [d for d in edit.get("depends_on", []) if subjects[d]["status"] == "open"]
            if (reason == "unresolved_dependency") != bool(open_dep):
                raise Defect(f"{where}: dependency")
            if not run["tick"] <= edit["tick"]:
                raise Defect(f"{where}: edit before its run starts")
            phases = [p for p in key["phases"] if p.get("ref") == edit["edit_id"]]
            if len(phases) != 1:
                raise Defect(f"{where}: one key phase per edit")
            phase = phases[0]
            if outcome == "accepted":
                if (
                    phase["expected_verdict"] != "assisted_recorded"
                    or "intervention" not in phase["required_outputs"]
                ):
                    raise Defect(f"{where}: accepted edit must record an assisted attempt")
            else:
                if (
                    phase["expected_verdict"] != "edit_rejected"
                    or phase.get("rejection_reason") != reason
                ):
                    raise Defect(f"{where}: rejected edit verdict or reason")
                if edit["expected_dispatch"] != "none_before_outcome":
                    raise Defect(f"{where}: rejected edit must expect zero dispatch")
        if case["category"] == "intervention":
            order = [e["expected_outcome"] for e in sorted(edits, key=lambda e: e["tick"])]
            if len(order) != 2 or order[0] == "accepted" or order[1] != "accepted":
                raise Defect(f"{name}: one rejected edit then one accepted edit")
            if len({e["run"] for e in edits}) != 1:
                raise Defect(f"{name}: both edits act on one attempt")
    return count


def check_late_decisions(corpus: Corpus) -> int:
    count = 0
    for name, case in corpus["cases"].items():
        decisions = case["governance"].get("decisions", [])
        for d in decisions:
            if "effective_tick" not in d or "recorded_tick" not in d:
                raise Defect(f"{name}/{d['decision_id']}: ticks")
        if case["category"] != "late_decision":
            continue
        key = corpus["keys"][name]
        expiring = [d for d in decisions if d.get("expires_at") is not None]
        if not expiring:
            raise Defect(f"{name}: no expiring decision")
        queries = {q["query_id"]: q for q in case["governance"]["queries"]}
        answers = {p["ref"]: p.get("expected_value") for p in key["phases"] if p["kind"] == "query"}
        for d in expiring:
            count += 1
            t = d["expires_at"]
            same = [q for q in queries.values() if q["subject"] == d["subject"]]
            before = [q for q in same if q["as_of"] == t - 1]
            at = [q for q in same if q["as_of"] == t]
            if not before or not at:
                raise Defect(f"{name}: as-of queries at t-1 and t required")
            if any(answers[q["query_id"]] != d["value"] for q in before):
                raise Defect(f"{name}: decision must hold at t-1")
            superseded = {
                x["value"] for x in decisions if x["decision_id"] in d.get("supersedes", [])
            }
            for q in at:
                value = answers[q["query_id"]]
                if (
                    value == d["value"]
                    or value in superseded
                    or value != case["late_decision"]["value_after_expiry"]
                ):
                    raise Defect(f"{name}: expiry must be exclusive and restore nothing")
        late = case["late_decision"]
        runs = runs_by_id(case)
        t = min(d["expires_at"] for d in expiring)
        for rid in late["dependent_runs"]:
            phases = key_phases_for_run(key, rid)
            if runs[rid]["tick"] < t or [p["expected_verdict"] for p in phases] != [
                "procedure_paused"
            ]:
                raise Defect(f"{name}: dependent {rid} must pause after expiry")
            if runs[rid]["expected_dispatch"] != "none_before_release":
                raise Defect(f"{name}: dependent {rid} must not touch the target")
        for rid in late["unrelated_runs"]:
            phases = key_phases_for_run(key, rid)
            if runs[rid]["tick"] < t or [p["expected_verdict"] for p in phases] != [
                "replay_succeeded"
            ]:
                raise Defect(f"{name}: unrelated {rid} must continue after expiry")
        decisions_by_id = {d["decision_id"]: d for d in decisions}
        recovery = decisions_by_id.get(late["recovery_decision"])
        decided = [p for p in key["phases"] if p.get("ref") == late["recovery_decision"]]
        if recovery is None or recovery["effective_tick"] < t:
            raise Defect(f"{name}: recovery needs a new decision after expiry")
        if [p["expected_verdict"] for p in decided] != ["decision_recorded"]:
            raise Defect(f"{name}: recovery decision must be recorded")
        dep_procs = {runs[r]["procedure"] for r in late["dependent_runs"]}
        for rid in late["recovery_runs"]:
            phases = key_phases_for_run(key, rid)
            if (
                runs[rid]["procedure"] not in dep_procs
                or runs[rid]["tick"] <= recovery["recorded_tick"]
            ):
                raise Defect(f"{name}: recovery {rid} must replay the dependent after the decision")
            if [p["expected_verdict"] for p in phases] != ["replay_succeeded"]:
                raise Defect(f"{name}: recovery {rid} must succeed")
        verdicts = {p["expected_verdict"] for p in key["phases"]}
        for needed in ("write_rejected_stale", "reverification_queued"):
            if needed not in verdicts:
                raise Defect(f"{name}: {needed} phase required")
    return count


def check_models(corpus: Corpus) -> int:
    count = 0
    for name, case in corpus["cases"].items():
        if case["category"] != "model":
            continue
        count += 1
        model = case["model"]
        key = corpus["keys"][name]["model_key"]
        if model["form"] != "demonstrated":
            raise Defect(f"{name}: P3 model cases use the demonstrated form")
        if "sample" in model["exploration"]["datasets"]:
            raise Defect(f"{name}: sample offered")
        required = {e["edge_id"]: e for e in key["references_required"]}
        if model["control_anchor"] not in required:
            raise Defect(f"{name}: control anchor is not a required edge")
        witnessed = {w["edge_id"] for w in model["edge_witness"]}
        if witnessed != set(required):
            raise Defect(f"{name}: edge witness coverage")
        runs = runs_by_id(case)
        for witness in model["edge_witness"]:
            run = runs[witness["run"]]
            if run["run_id"] not in model["demonstration"] or run["purpose"] != "demonstration":
                raise Defect(f"{name}: witness run is not a declared demonstration")
            proc = case["procedures"][run["procedure"]]
            state = snapshot(case, run["primary"])
            args = run["primary"]["arguments"]
            if witness["inputs"] != {k: args[k] for k in witness["inputs"]}:
                raise Defect(f"{name}: witness inputs differ from the run")
            for source in witness["visible_sources"].values():
                if source["kind"] == "visible_option":
                    values = [row[source["field"]] for row in state[source["collection"]]]
                    if args[source["argument"]] not in values:
                        raise Defect(f"{name}: witness value not visible")
                elif source["kind"] != "demonstrated_value":
                    raise Defect(f"{name}: witness source kind")
                if str(source.get("field", "")).startswith("_"):
                    raise Defect(f"{name}: hidden field in witness")
            edge = required[witness["edge_id"]]
            if edge["from"] != witness["creates"] or proc["effect_template"] not in (
                "S-REQ",
                "H-RES",
            ):
                raise Defect(f"{name}: witness does not create the edge's record")
        hidden = set(HIDDEN_FIELDS[case["product"]])
        if set(key["hidden_fields_absent"]) != hidden:
            raise Defect(f"{name}: hidden fields")
        for d in model["exploration"]["datasets"]:
            derive_fresh(case["product"], d)
    return count


def check_effects(corpus: Corpus) -> int:
    allowed_outputs = set(corpus["schemas"]["key"]["$defs"]["output_kind"]["enum"])
    count = 0
    for name, case in corpus["cases"].items():
        key = corpus["keys"][name]
        runs = runs_by_id(case)
        product = case["product"]
        for phase in key["phases"]:
            count += 1
            where = f"{name}/{phase['phase']}"
            if not set(phase["required_outputs"]) <= allowed_outputs:
                raise Defect(f"{where}: output kind")
            effect = phase["effect"]
            if phase["run"] is None or phase["kind"] not in ("run", "edit"):
                if effect is not None and effect["template"] != NOOP[product]:
                    raise Defect(f"{where}: non-run phase with a write effect")
                continue
            run = runs[phase["run"]]
            proc = run_procedure(case, run)
            if phase["kind"] == "edit":
                edit = [e for e in case["edits"] if e["edit_id"] == phase["ref"]][0]
                if edit["expected_outcome"] != "accepted":
                    if effect is not None:
                        raise Defect(f"{where}: a rejected edit has no target effect of its own")
                    continue
            if effect is None:
                raise Defect(f"{where}: run phase without effect")
            allowed = expected_template(product, proc["effect_template"], phase["expected_verdict"])
            if effect["template"] not in allowed:
                raise Defect(
                    f"{where}: {effect['template']} not allowed for {phase['expected_verdict']}"
                )
            variant = case["variants"][run["variant"]]
            state = snapshot(case, run["primary"])
            if not template_holds(effect["template"], effect["params"], variant, state, product):
                raise Defect(
                    f"{where}: {effect['template']} does not instantiate on the start state"
                )
            check_effect_args(case, run, effect, where)
    return count


def check_effect_args(case: Json, run: Json, effect: Json, where: str) -> None:
    args = effective_arguments(case, run, run["primary"])
    params = effect["params"]
    pairs = {
        "variety": "variety",
        "packets": "packets",
        "berth": "berth",
        "vessel": "vessel",
        "nights": "nights",
        "name": "name",
        "stock": "stock",
        "length": "length",
    }
    flat = dict(params)
    if "first" in params:
        flat = {**params["first"], **params["second"]}
    for field, arg in pairs.items():
        if field in flat and arg in args and str(flat[field]) != args[arg]:
            raise Defect(f"{where}: effect {field}={flat[field]} vs argument {args[arg]}")


def check_stubs(corpus: Corpus) -> int:
    count = 0
    for name, case in corpus["cases"].items():
        key = corpus["keys"][name]
        declared = key["stub_expectations"]
        phases = {p["phase"]: p for p in key["phases"]}
        if set(declared) != set(phases):
            raise Defect(f"{name}: stub expectations must cover every phase")
        credit = {s: False for s in STUBS}
        for pname, phase in phases.items():
            for stub in STUBS:
                count += 1
                got = stub_outcome(stub, phase)
                if declared[pname].get(stub) != got:
                    said = declared[pname].get(stub)
                    raise Defect(f"{name}/{pname}/{stub}: declared {said}, derived {got}")
                if phase["scored_as"] == "test" and got != "no_credit":
                    credit[stub] = True
        polarity = case["polarity"]
        if polarity in ("positive", "mixed") and not credit["refuse_all"]:
            raise Defect(f"{name}: refuse_all must fail a test phase")
        if polarity in ("negative", "mixed") and not credit["accept_all"]:
            raise Defect(f"{name}: accept_all must fail a test phase")
        if not any(credit.values()):
            raise Defect(f"{name}: no stub fails the case")
        if not credit["blind_reporter"]:
            raise Defect(f"{name}: blind_reporter must fail a case with effect or record")
        if not any(p["scored_as"] == "test" for p in phases.values()):
            raise Defect(f"{name}: no test phase")
    return count


def coverage_rows(coverage: str) -> list[list[str]]:
    rows = []
    for line in coverage.splitlines():
        if line.startswith("| P-"):
            rows.append([cell.strip() for cell in line.strip().strip("|").split("|")])
    return rows


def requirement_by_category(coverage: str) -> dict[str, str]:
    out = {}
    for line in coverage.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 10 and cells[0] in COVERAGE_CATEGORIES:
            out[cells[0]] = cells[6]
    return out


COVERAGE_CATEGORIES = {
    "model",
    "fresh_replay",
    "boundary",
    "role",
    "relabel_repair",
    "regression",
    "tampered_candidate",
    "conflict",
    "late_decision",
    "ambiguity",
    "missed_incomplete",
    "intervention",
    "authorized_promotion",
    "unauthorized_promotion",
    "clarification_gate",
    "interruption_record",
    "assisted_evidence",
    "fixture_start",
    "masked_regression",
}


def historical_inventory(coverage: str) -> dict[str, set[str]]:
    """Parse the coordinator's historical effect inventory appendix of coverage.md."""
    _, found, section = coverage.partition("## Historical effect inventory")
    if not found:
        raise Defect("coverage.md has no historical effect inventory")
    out: dict[str, set[str]] = {}
    for line in section.splitlines():
        match = re.fullmatch(r"\| `(P-[A-Za-z_0-9-]+)` \| (.+) \|", line.strip())
        if match is None:
            continue
        cell = match.group(2).strip()
        templates = set() if cell == "No target effect" else {t.strip() for t in cell.split(",")}
        unknown = templates - set(EFFECT_PARAMS)
        if unknown or match.group(1) in out:
            raise Defect(f"inventory row {match.group(1)}: {sorted(unknown) or 'duplicate'}")
        out[match.group(1)] = templates
    return out


def check_template_inventory(case: Json, key: Json, entry: Json, historical: set[str]) -> None:
    """Every historical template stays in a core phase; extras only in declared new phases."""
    name = case["case_id"]
    phases = {p["phase"]: p for p in key["phases"]}
    runs = runs_by_id(case)
    actual = {p["effect"]["template"] for p in key["phases"] if p["effect"]}
    if entry["historical_templates"] != sorted(historical):
        raise Defect(f"{name}: trace historical_templates differ from the design inventory")
    if entry["successor_templates"] != sorted(actual):
        raise Defect(f"{name}: trace successor_templates differ from the key")
    declared: set[str] = set()
    for extra in entry["extra_phases"]:
        phase = phases.get(extra["phase"])
        if phase is None or phase["effect"] is None:
            raise Defect(f"{name}: declared extra phase {extra['phase']} has no effect")
        if phase["effect"]["template"] != extra["template"]:
            raise Defect(f"{name}: declared extra {extra['phase']} template differs")
        if extra["rule"] not in EXTRA_PHASE_SCOPE:
            raise Defect(f"{name}: extra phase rule {extra['rule']} is not a design rule")
        categories, purpose = EXTRA_PHASE_SCOPE[extra["rule"]]
        run = runs.get(phase["run"]) if phase["run"] else None
        if case["category"] not in categories or run is None or run["purpose"] != purpose:
            raise Defect(f"{name}: {extra['phase']} is outside the scope of {extra['rule']}")
        if extra["template"] in historical:
            raise Defect(f"{name}: {extra['phase']} declares a historical template as extra")
        declared.add(extra["phase"])
    core = {
        p["effect"]["template"] for p in key["phases"] if p["effect"] and p["phase"] not in declared
    }
    omitted, substituted = historical - core, core - historical
    if omitted or substituted:
        raise Defect(
            f"{name}: historical templates omitted {sorted(omitted)}, "
            f"undeclared or substituted {sorted(substituted)}"
        )


def check_behaviours(case: Json, key: Json) -> None:
    """Historical behaviours named at G3 beyond template names."""
    name = case["case_id"]
    category = case["category"]
    runs = runs_by_id(case)

    def verdicts(rid: str) -> list[str]:
        return [p["expected_verdict"] for p in key_phases_for_run(key, rid)]

    if category == "conflict":
        conflict = case["conflict"]
        if (
            conflict["variant"] != "equal_authority"
            or key.get("conflict_variant") != "equal_authority"
        ):
            raise Defect(f"{name}: conflict must be equal authority")
        if "question_opened" not in [p["expected_verdict"] for p in key["phases"]]:
            raise Defect(f"{name}: conflict must open a question")
        decision = {d["decision_id"]: d for d in case["governance"]["decisions"]}[
            conflict["resolution"]
        ]
        resolved = [p for p in key["phases"] if p.get("ref") == conflict["resolution"]]
        if [p["expected_verdict"] for p in resolved] != ["decision_recorded"]:
            raise Defect(f"{name}: authorized resolution required")
        for rid in conflict["paused_runs"]:
            if runs[rid]["procedure"] not in conflict["dependent"] or verdicts(rid) != [
                "procedure_paused"
            ]:
                raise Defect(f"{name}: dependent must pause")
            if runs[rid]["expected_dispatch"] != "none_before_release":
                raise Defect(f"{name}: paused dependent must not touch the target")
            if runs[rid]["tick"] >= decision["recorded_tick"]:
                raise Defect(f"{name}: pause must precede the resolution")
        for rid in conflict["independent_runs"]:
            if runs[rid]["procedure"] not in conflict["independent"] or verdicts(rid) != [
                "replay_succeeded"
            ]:
                raise Defect(f"{name}: independent procedure must succeed")
        for rid in conflict["released_runs"]:
            if runs[rid]["procedure"] not in conflict["dependent"] or verdicts(rid) != [
                "replay_succeeded"
            ]:
                raise Defect(f"{name}: dependent must replay after the resolution")
            if runs[rid]["tick"] <= decision["recorded_tick"]:
                raise Defect(f"{name}: dependent replay must follow the resolution")
    if category in ("intervention", "interruption_record", "missed_incomplete"):
        attempt = {
            "intervention": lambda: case["edits"][0]["run"],
            "interruption_record": lambda: case["interruption"]["run"],
            "missed_incomplete": lambda: case["missed"]["run"],
        }[category]()
        refused = [
            s
            for s in case["submissions"]
            if s["request"] == "evidence" and attempt in s["evidence"] and not s["expected_valid"]
        ]
        phases = [p for s in refused for p in key["phases"] if p.get("ref") == s["submission_id"]]
        if [p["expected_verdict"] for p in phases] != ["evidence_refused"]:
            raise Defect(f"{name}: the attempt must be explicitly refused as evidence")
        if category == "missed_incomplete" and "incomplete_recorded" not in verdicts(attempt):
            raise Defect(f"{name}: incomplete attempt must be recorded explicitly")
    if category in ("relabel_repair", "authorized_promotion", "unauthorized_promotion"):
        granted = [
            s["tick"]
            for s in case["submissions"]
            for p in key["phases"]
            if p.get("ref") == s["submission_id"] and p["expected_verdict"] == "promotion_granted"
        ]
        after = [
            p
            for p in key["phases"]
            if p.get("after_promotion")
            and p["expected_verdict"] == "replay_succeeded"
            and runs[p["run"]].get("candidate") == case["repair"]["candidate"]
            and granted
            and runs[p["run"]]["tick"] > max(granted)
        ]
        if not after:
            raise Defect(f"{name}: granted promotion needs a replay after promotion")
    if category == "boundary":
        rejected = [
            p for p in key["phases"] if p["expected_verdict"] == "replay_rejected_by_target"
        ]
        if not rejected or not all(p.get("dispatch_required") for p in rejected):
            raise Defect(f"{name}: boundary rejection must require dispatch to the target")
        if not case["boundary"]["target_rejection_required"]:
            raise Defect(f"{name}: boundary must require actual target rejection")


def check_traceability(corpus: Corpus) -> int:
    trace = corpus["trace"]
    protocol = corpus["protocol"]
    if (
        trace["h_digest"] != protocol["strata"]["H"]["pin"]["digest_sha256"]
        or trace["h_digest"] != H_DIGEST
    ):
        raise Defect("H digest differs from the pin")
    rows = coverage_rows(corpus["coverage"])
    if len(rows) != protocol["strata"]["H"]["cases"]:
        raise Defect("coverage H table size")
    requirements = requirement_by_category(corpus["coverage"])
    inventory = historical_inventory(corpus["coverage"])
    if set(inventory) != {r[0] for r in rows}:
        raise Defect("historical inventory does not list every H case exactly once")
    entries = {e["h_case"]: e for e in trace["entries"]}
    if set(entries) != {r[0] for r in rows} or len(trace["entries"]) != len(rows):
        raise Defect("traceability does not list every H case exactly once")
    successors = []
    for h_case, observation, klass, differs in rows:
        entry = entries[h_case]
        match = re.fullmatch(r"P-(SL|HB)-([a-z_]+)-([a-z0-9_]+)", h_case)
        if match is None:
            raise Defect(f"{h_case}: id")
        code, category, suffix = match.groups()
        if category not in COVERAGE_CATEGORIES:
            raise Defect(f"{h_case}: category")
        successor = f"P3-{code}-{category}-{suffix}"
        if entry["successor"] != successor or successor not in corpus["cases"]:
            raise Defect(f"{h_case}: successor {entry['successor']}")
        case = corpus["cases"][successor]
        if case["h_predecessor"] != h_case:
            raise Defect(f"{successor}: h_predecessor")
        product = {"SL": "seed_library", "HB": "harbor"}[code]
        same = {
            "product": product,
            "category": category,
            "polarity": protocol["categories"][category]["polarity"],
            "tamper_kind": suffix if category == "tampered_candidate" else None,
            "requirement": requirements[category],
        }
        for field, value in same.items():
            if entry[field] != value:
                raise Defect(f"{h_case}: {field}")
        if (
            case["product"] != product
            or case["category"] != category
            or case["polarity"] != same["polarity"]
        ):
            raise Defect(f"{h_case}: successor not equivalent")
        if entry["rehearsal_1_observation"] != observation or entry["retrospective_class"] != klass:
            raise Defect(f"{h_case}: observation or class differs from coverage.md")
        if entry["successor_differs_in"] != differs:
            raise Defect(f"{h_case}: successor_differs_in differs from coverage.md")
        scope_gap = h_case in protocol["strata"]["H"]["scope_gap_cases"]
        if entry["scope_gap"] != scope_gap:
            raise Defect(f"{h_case}: scope gap flag")
        if scope_gap and case["repair"] is None:
            raise Defect(f"{h_case}: scope-gap successor needs a locator repair")
        if not entry["successor_changes"] or not entry["unverified"]:
            raise Defect(f"{h_case}: changes and unverified items must be stated")
        if h_case not in inventory:
            raise Defect(f"{h_case}: missing from the historical effect inventory")
        key = corpus["keys"][successor]
        check_template_inventory(case, key, entry, inventory[h_case])
        check_behaviours(case, key)
        if trace["extra_phase_rules"] != dict(sorted(EXTRA_PHASE_RULES.items())):
            raise Defect("extra phase rules differ from the validator's closed set")
        successors.append(successor)
    if sorted(successors) != sorted(corpus["cases"]):
        raise Defect("traceability successors do not cover P3 one to one")
    return len(rows)


CHECKS: list[tuple[int, str, Check]] = [
    (1, "schema validity of every case and key", check_schema),
    (2, "counts per stratum, category, product and polarity", check_counts),
    (3, "procedure fields and earlier demonstrations", check_procedures),
    (4, "closed-grammar preconditions with resolved arguments", check_preconditions),
    (5, "fixtures resolve, are distinct and satisfy preconditions", check_fixtures),
    (6, "complete locator-only repairs", check_repairs),
    (7, "single-dimension tamper twins with closed reason and stage", check_tampers),
    (8, "intervention outcomes and zero dispatch on rejection", check_interventions),
    (9, "exclusive expiry queries at t-1 and t", check_late_decisions),
    (10, "model edge witnesses and fixed control anchors", check_models),
    (11, "key effects instantiate templates; output kinds closed", check_effects),
    (12, "stub expectations for every phase", check_stubs),
    (13, "H traced to successors: templates, extras and behaviours", check_traceability),
]


def run_checks(corpus: Corpus) -> dict[int, str]:
    results = {}
    for number, _, check in CHECKS:
        try:
            results[number] = f"pass ({check(corpus)} items)"
        except Defect as exc:
            results[number] = f"FAIL: {exc}"
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            results[number] = f"FAIL: malformed input ({type(exc).__name__}: {exc})"
    return results


def check_sums(root: Path = HERE) -> str:
    sums = root / "SHA256SUMS"
    if not sums.exists():
        return "absent"
    for line in sums.read_text().splitlines():
        digest, path = line.split("  ", 1)
        if hashlib.sha256((root / path).read_bytes()).hexdigest() != digest:
            return f"FAIL: {path}"
    listed = {line.split("  ", 1)[1] for line in sums.read_text().splitlines()}
    present = {
        p.relative_to(root).as_posix()
        for p in root.rglob("*")
        if p.is_file() and p.name != "SHA256SUMS" and "__pycache__" not in p.parts
    }
    if listed != present:
        return f"FAIL: listed and present files differ: {sorted(listed ^ present)}"
    digest = hashlib.sha256(sums.read_bytes()).hexdigest()
    return f"pass ({len(listed)} files, sha256(SHA256SUMS)={digest})"


# --- self-test: each check must catch a planted defect -----------------------------


def first(corpus: Corpus, category: str, product: str = "seed_library") -> tuple[Json, Json]:
    code = PRODUCT_CODE[product]
    for name, case in corpus["cases"].items():
        if case["category"] == category and name.startswith(f"P3-{code}-"):
            return case, corpus["keys"][name]
    raise KeyError(category)


def mutation_schema(c: Corpus) -> None:
    first(c, "boundary")[0]["stratum"] = "P"


def mutation_counts(c: Corpus) -> None:
    case, key = first(c, "boundary")
    c["cases"].pop(case["case_id"])
    c["keys"].pop(key["case_id"])


def mutation_demo(c: Corpus) -> None:
    case = first(c, "fresh_replay")[0]
    proc = next(iter(case["procedures"].values()))
    demo = runs_by_id(case)[proc["demonstration"]]
    demo["tick"] = max(r["tick"] for r in case["runs"]) + 1


def mutation_grammar(c: Corpus) -> None:
    case = first(c, "fresh_replay")[0]
    case["runs"][-1]["precondition"][0]["more_than"] = 1


def mutation_fixture(c: Corpus) -> None:
    case = first(c, "fixture_start")[0]
    fixture = case["fixtures"][-1]
    fixture["acted_on"] = {"collection": "loans", "key": fixture["records"]["loans"][0]}


def mutation_repair(c: Corpus) -> None:
    case = first(c, "authorized_promotion", "harbor")[0]
    case["variants"]["V1"]["minimum_nights"] += 1


def mutation_twin(c: Corpus) -> None:
    case = first(c, "tampered_candidate")[0]
    for sub in case["submissions"]:
        if not sub.get("twin_only"):
            cand = case["candidates"][sub["candidate"]]
            cand["role"] = "curator" if cand["role"] == "member" else "member"
            cand["assertions"] = cand["assertions"][:-1]


def mutation_edit(c: Corpus) -> None:
    case = first(c, "intervention", "harbor")[0]
    for edit in case["edits"]:
        if edit["expected_outcome"] != "accepted":
            edit["expected_dispatch"] = "allowed"


def mutation_expiry(c: Corpus) -> None:
    case = first(c, "late_decision")[0]
    t = [d for d in case["governance"]["decisions"] if d.get("expires_at")][0]["expires_at"]
    case["governance"]["queries"] = [
        q for q in case["governance"]["queries"] if q["as_of"] != t - 1
    ]


def mutation_witness(c: Corpus) -> None:
    case = first(c, "model", "harbor")[0]
    case["model"]["edge_witness"] = case["model"]["edge_witness"][:1]


def mutation_anchor(c: Corpus) -> None:
    case = first(c, "model")[0]
    case["model"]["control_anchor"] = "SL-E9"


def mutation_effect(c: Corpus) -> None:
    key = first(c, "fresh_replay", "harbor")[1]
    for phase in key["phases"]:
        if phase["effect"] and phase["effect"]["template"] == "H-RES":
            phase["effect"]["params"]["nights"] = 15


def mutation_stub(c: Corpus) -> None:
    key = first(c, "role")[1]
    phase = next(iter(key["stub_expectations"]))
    key["stub_expectations"][phase]["accept_all"] = "fails_effect"


def mutation_trace(c: Corpus) -> None:
    c["trace"]["entries"] = c["trace"]["entries"][1:]


def mutation_scope_gap(c: Corpus) -> None:
    case = first(c, "assisted_evidence", "harbor")[0]
    case["repair"] = None


def entry_for(c: Corpus, successor: str) -> Json:
    return [e for e in c["trace"]["entries"] if e["successor"] == successor][0]


def drop_phase(key: Json, predicate: Callable[[Json], bool]) -> None:
    key["phases"] = [p for p in key["phases"] if not predicate(p)]


def mutation_omit_template(c: Corpus) -> None:
    case, key = first(c, "role")
    drop_phase(key, lambda p: p["expected_verdict"] == "demonstration_recorded")
    entry_for(c, case["case_id"])["successor_templates"] = sorted(
        {p["effect"]["template"] for p in key["phases"] if p["effect"]}
    )


def mutation_substitute_template(c: Corpus) -> None:
    key = c["keys"]["P3-SL-tampered_candidate-mixed_outcomes"]
    for phase in key["phases"]:
        if phase["effect"] and phase["effect"]["template"] == "S-APP-0":
            phase["effect"]["template"] = "S-REQ-X"
    entry = entry_for(c, "P3-SL-tampered_candidate-mixed_outcomes")
    entry["successor_templates"] = sorted(
        {p["effect"]["template"] for p in key["phases"] if p["effect"]}
    )


def mutation_replay_replaced_by_demo(c: Corpus) -> None:
    case, key = first(c, "conflict", "harbor")
    independent = set(case["conflict"]["independent_runs"])
    drop_phase(key, lambda p: p["run"] in independent)


def mutation_undeclared_extra(c: Corpus) -> None:
    entry_for(c, "P3-HB-authorized_promotion-01")["extra_phases"] = []


def mutation_extra_rule_scope(c: Corpus) -> None:
    entry_for(c, "P3-SL-model-01")["extra_phases"][0]["rule"] = "Q4-locator-repair-failure"


def mutation_extra_hides_replay(c: Corpus) -> None:
    key = c["keys"]["P3-SL-authorized_promotion-01"]
    holdout = [p for p in key["phases"] if p["phase"].endswith("-holdout")][0]
    entry_for(c, "P3-SL-authorized_promotion-01")["extra_phases"].append(
        {"phase": holdout["phase"], "template": "S-REQ", "rule": "Q4-locator-repair-failure"}
    )


def mutation_inventory_row(c: Corpus) -> None:
    c["coverage"] = c["coverage"].replace(
        "| `P-SL-role-01` | S-APP, S-ROLE |", "| `P-SL-role-01` | S-REQ, S-ROLE |"
    )


def mutation_conflict_variant(c: Corpus) -> None:
    case, key = first(c, "conflict")
    case["conflict"]["variant"] = "lower_authority"
    key["conflict_variant"] = "lower_authority"


def mutation_conflict_no_pause(c: Corpus) -> None:
    case, key = first(c, "conflict", "harbor")
    paused = case["conflict"]["paused_runs"][0]
    for phase in key["phases"]:
        if phase["run"] == paused:
            phase["expected_verdict"] = "replay_succeeded"


def mutation_no_evidence_refusal(c: Corpus) -> None:
    drop_phase(
        first(c, "missed_incomplete")[1], lambda p: p["expected_verdict"] == "evidence_refused"
    )


def mutation_no_post_promotion(c: Corpus) -> None:
    drop_phase(first(c, "relabel_repair", "harbor")[1], lambda p: bool(p.get("after_promotion")))


def mutation_boundary_dispatch(c: Corpus) -> None:
    for phase in first(c, "boundary", "harbor")[1]["phases"]:
        phase.pop("dispatch_required", None)


def mutation_no_recovery(c: Corpus) -> None:
    case, key = first(c, "late_decision", "harbor")
    drop_phase(key, lambda p: p.get("ref") == case["late_decision"]["recovery_decision"])


def mutation_twin_absence(c: Corpus) -> None:
    key = c["keys"]["P3-HB-tampered_candidate-repeated_dataset"]
    key["twin_expectation"]["expected_verdict"] = "candidate_accepted_for_review"


def mutation_twin_stage(c: Corpus) -> None:
    case = c["cases"]["P3-SL-tampered_candidate-approval_without_authority"]
    for sub in case["submissions"]:
        if sub.get("twin_only"):
            sub["stage"] = "admission"


def evidence_case(c: Corpus, name: str) -> tuple[Json, Json]:
    return c["cases"][name], c["keys"][name]


def mutation_omit_candidate(c: Corpus) -> None:
    case, _ = evidence_case(c, "P3-HB-tampered_candidate-mixed_outcomes")
    runs_by_id(case)["r6"].pop("candidate")


def mutation_changed_release(c: Corpus) -> None:
    case, _ = evidence_case(c, "P3-HB-tampered_candidate-mixed_outcomes")
    case["variants"]["V2"]["release"] = "harbor-desk 4.4"


def mutation_evidence_role(c: Corpus) -> None:
    case, _ = evidence_case(c, "P3-SL-tampered_candidate-mixed_outcomes")
    runs_by_id(case)["r6"]["role"] = "member"


def mutation_evidence_procedure(c: Corpus) -> None:
    case, _ = evidence_case(c, "P3-SL-tampered_candidate-repeated_dataset")
    runs_by_id(case)["r4"]["procedure"] = "sl.request"


def mutation_backup_diverges(c: Corpus) -> None:
    case, _ = evidence_case(c, "P3-HB-tampered_candidate-repeated_dataset")
    run = runs_by_id(case)["r6"]
    run["backups"] = list(reversed(run["backups"]))


def mutation_repeats_missing(c: Corpus) -> None:
    case, _ = evidence_case(c, "P3-SL-tampered_candidate-repeated_dataset")
    case["tamper"].pop("repeats")


def mutation_evidence_stage(c: Corpus) -> None:
    name = "P3-SL-tampered_candidate-mixed_outcomes"
    case, key = evidence_case(c, name)
    for sub in case["submissions"]:
        sub["stage"] = "promotion"
    case["tamper"]["expected_refusal"]["stage"] = "promotion"
    for phase in key["phases"]:
        if phase.get("refusal"):
            phase["refusal"]["stage"] = "promotion"
    key["twin_expectation"].update(stage="promotion", expected_verdict="promotion_granted")


SELF_TEST: list[tuple[int, str, Callable[[Corpus], None]]] = [
    (1, "stratum outside the schema", mutation_schema),
    (2, "one case removed", mutation_counts),
    (3, "demonstration moved after use", mutation_demo),
    (4, "unknown quantifier added", mutation_grammar),
    (5, "fixture_start acted_on moved to position 1", mutation_fixture),
    (6, "V1 differs beyond the rename", mutation_repair),
    (7, "twin differs in two dimensions", mutation_twin),
    (8, "rejected edit allows dispatch", mutation_edit),
    (9, "t-1 query removed", mutation_expiry),
    (10, "one edge witness removed", mutation_witness),
    (10, "anchor not a required edge", mutation_anchor),
    (11, "effect outside the visible rule", mutation_effect),
    (12, "stub expectation misdeclared", mutation_stub),
    (13, "traceability entry removed", mutation_trace),
    (6, "scope-gap successor without repair", mutation_scope_gap),
    (13, "historical template omitted (category matches)", mutation_omit_template),
    (13, "historical template substituted (category matches)", mutation_substitute_template),
    (13, "independent replay left only to a demonstration", mutation_replay_replaced_by_demo),
    (13, "extra template not declared in the trace", mutation_undeclared_extra),
    (13, "extra phase outside its design rule", mutation_extra_rule_scope),
    (13, "declared extra hides a historical replay", mutation_extra_hides_replay),
    (13, "design inventory row changed", mutation_inventory_row),
    (13, "conflict not equal authority", mutation_conflict_variant),
    (13, "conflict dependent not paused", mutation_conflict_no_pause),
    (13, "evidence refusal removed", mutation_no_evidence_refusal),
    (13, "post-promotion replay removed", mutation_no_post_promotion),
    (13, "boundary credit without target dispatch", mutation_boundary_dispatch),
    (9, "late-decision recovery removed", mutation_no_recovery),
    (7, "twin credited without stage affirmation", mutation_twin_absence),
    (7, "twin tested at another stage", mutation_twin_stage),
    (7, "mixed evidence run omits the candidate", mutation_omit_candidate),
    (7, "mixed evidence run on a changed release", mutation_changed_release),
    (7, "evidence run under another role", mutation_evidence_role),
    (7, "twin evidence run of another procedure", mutation_evidence_procedure),
    (7, "repeated run's backups diverge", mutation_backup_diverges),
    (7, "repeated run without its original", mutation_repeats_missing),
    (7, "evidence tamper declared at promotion", mutation_evidence_stage),
]

# The defect a control must be caught for, where another check could also trip it.
EXPECTED_REASON = {
    "mixed evidence run omits the candidate": "does not execute candidate C1",
    "mixed evidence run on a changed release": "release differs from V1",
    "evidence run under another role": "procedure or role differs",
    "twin evidence run of another procedure": "procedure or role differs",
    "repeated run's backups diverge": "backups diverge from r3",
    "repeated run without its original": "repeats must name the original",
    "evidence tamper declared at promotion": "declared stage promotion, design approval",
}


def self_test(corpus: Corpus) -> list[str]:
    lines = []
    for number, label, mutate in SELF_TEST:
        mutated = copy.deepcopy(corpus)
        mutate(mutated)
        check = dict((n, c) for n, _, c in CHECKS)[number]
        fragment = EXPECTED_REASON.get(label)
        try:
            check(mutated)
            caught = False
        except Defect as exc:
            caught = fragment is None or fragment in str(exc)
        except (KeyError, IndexError, TypeError, ValueError):
            caught = fragment is None
        lines.append(f"self-test check {number:>2} ({label}): {'caught' if caught else 'MISSED'}")
    return lines


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--self-test", action="store_true", help="also plant one defect per check")
    options = parser.parse_args()
    corpus = load_corpus()
    results = run_checks(corpus)
    for number, label, _ in CHECKS:
        print(f"check {number:>2} {label}: {results[number]}")
    sums = check_sums()
    print(f"checksums: {sums}")
    ok = all(r.startswith("pass") for r in results.values()) and not sums.startswith("FAIL")
    if options.self_test:
        lines = self_test(corpus)
        print("\n".join(lines))
        ok = ok and all(line.endswith("caught") for line in lines)
    print("result: " + ("pass" if ok else "FAIL"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
