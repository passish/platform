"""Acceptance run plan: ``trial.plan_runs`` rotation and seed function over fresh cases.

The calibration plan derives ``seed_base`` from (schedule, repeat, product, variant). Here
the variant name is replaced by the private case key and the schedule is renamed, so A and
B of one case and repeat get the same seeds and no seed is shared with calibration. Case
IDs and run IDs are random and opaque; the mapping to case keys stays with the evaluator.
"""

import hashlib
import secrets
from typing import Any

SEED_SCHEDULE = "p03-acceptance-seeds-1"


def seed_base(schedule: str, repeat: int, product: str, case_key: str) -> int:
    return int(
        hashlib.sha256(f"{schedule}:{repeat}:{product}:{case_key}".encode()).hexdigest()[:7], 16
    )


def request_seed(base: int, index: int) -> int:
    return (base * 1000 + index) % 2**31


def plan_runs(
    case_set: list[dict[str, Any]], configs: list[str], repeats: int
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    cases = [
        {
            "case_id": "case-" + secrets.token_hex(6),
            "case_key": c["case_key"],
            "product": c["product"],
        }
        for c in case_set
    ]
    runs: list[dict[str, Any]] = []
    for repeat in range(repeats):
        shift = repeat % len(cases)
        for index, case in enumerate(cases[shift:] + cases[:shift]):
            turn = (repeat + index) % len(configs)
            for config in configs[turn:] + configs[:turn]:
                runs.append(
                    {
                        "run_id": "run-" + secrets.token_hex(8),
                        "case_id": case["case_id"],
                        "configuration": config,
                        "attempt": repeat + 1,
                        "order": len(runs),
                        "seed_base": seed_base(
                            SEED_SCHEDULE, repeat, case["product"], case["case_key"]
                        ),
                    }
                )
    return cases, runs
