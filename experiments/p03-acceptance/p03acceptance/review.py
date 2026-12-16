"""Prepare a private case set for independent review. Writes only inside the private store.

    python -m p03acceptance.review --private DIR

Reads ``DIR/cases.json``. It checks the store location, the schema and the freeze binding.
It derives each case's reference-journey facts and checks every proof. Then it writes
``DIR/review.md`` and ``DIR/review.json``. On stdout it prints only digests and counts,
which are safe to commit. No candidate, runner, browser, model or network is used.
"""

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from . import cases, fixtures

MANIFEST = Path(__file__).resolve().parents[1] / "freeze/manifest-4fdb062.json"


def prepare(doc: dict[str, Any]) -> dict[str, Any]:
    rows = []
    for case in doc["cases"]:
        journey = fixtures.reference(case, doc["fixture_revision"])
        rows.append(
            {
                "case_key": case["case_key"],
                "product": case["product"],
                "category": case["category"],
                "expected": case["expected"],
                "review_flags": case.get("review_flags", []),
                "rationale": case.get("rationale", ""),
                "journey": journey["steps"],
                "stopped": journey["stopped"],
                "observed": cases.observed(journey, case["product"]),
                "proof_problems": cases.proof_problems(case, journey),
                "key_view_sha256": cases.digest(cases.key_view(doc, case)),
            }
        )
    return {
        "case_set_sha256": cases.digest(doc),
        "frozen_manifest_sha256": doc["frozen_manifest_sha256"],
        "review": doc["review"],
        "cases": rows,
    }


def markdown(doc: dict[str, Any], review: dict[str, Any]) -> str:
    out = [
        "# #86 fresh case set: private review",
        "",
        f"Case set SHA-256: `{review['case_set_sha256']}`",
        f"Frozen manifest SHA-256: `{review['frozen_manifest_sha256']}`",
        f"Review state: {doc['review']['state']}; generator {doc['review']['generator']}; "
        f"reviewer {doc['review']['reviewer']}",
        "",
        "Evaluator-only. Do not copy into the repository, a candidate workspace or a PR.",
        "",
    ]
    by_key = {c["case_key"]: c for c in doc["cases"]}
    for row in review["cases"]:
        case = by_key[row["case_key"]]
        out += [
            f"## {row['case_key']} ({row['product']}, {row['category']})",
            "",
            f"Expected: `{json.dumps(row['expected'])}`",
            f"Rationale: {row['rationale']}",
            f"Fixture: `{json.dumps(case['fixture'], sort_keys=True)}`",
            f"Requested (key): `{json.dumps(case['requested'], sort_keys=True)}`",
            f"Review flags: {', '.join(row['review_flags']) or 'none'}",
            f"Proof problems: {', '.join(row['proof_problems']) or 'none'}",
            "",
            "Reference journey (facts the frozen adapter-1 would return):",
            "",
        ]
        for n, step in enumerate(row["journey"], 1):
            labels = step["adapter_labels"]
            missing = [k for k, v in labels.items() if not v]
            note = f" — adapter labels absent: {missing}" if missing else ""
            out.append(f"{n}. `{step['action']}` → `{json.dumps(step['facts'])}`{note}")
        if row["stopped"]:
            out.append(f"\nJourney stops: `{row['stopped']}`")
        out += ["", f"Observed: `{json.dumps(row['observed'], sort_keys=True)}`", ""]
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--private", type=Path, required=True)
    args = parser.parse_args(argv)
    store: Path = args.private
    location = cases.location_problems(store)
    if location:
        print(json.dumps({"location_problems": location}))
        return 2
    doc = json.loads((store / "cases.json").read_text())
    manifest = json.loads(MANIFEST.read_text())
    problems = cases.schema_problems(doc)
    if doc.get("frozen_manifest_sha256") != manifest["manifest_sha256"]:
        problems.append("frozen_manifest_sha256")
    if problems:
        print(json.dumps({"schema_problems": problems}))
        return 2
    review = prepare(doc)
    (store / "review.json").write_text(json.dumps(review, indent=1, sort_keys=True) + "\n")
    (store / "review.md").write_text(markdown(doc, review))
    for name in ("review.json", "review.md"):
        (store / name).chmod(0o600)
    failing = [r["case_key"] for r in review["cases"] if r["proof_problems"]]
    summary = {
        "case_set_sha256": review["case_set_sha256"],
        "review_json_sha256": cases.digest(review),
        "frozen_manifest_sha256": manifest["manifest_sha256"],
        "cases": len(doc["cases"]),
        "per_product": dict(sorted(Counter(c["product"] for c in doc["cases"]).items())),
        "cases_with_proof_problems": len(failing),
        "flagged_for_review": sum(1 for c in doc["cases"] if c.get("review_flags")),
    }
    print(json.dumps(summary, sort_keys=True))
    return 1 if failing else 0


if __name__ == "__main__":
    sys.exit(main())
