"""Run the exported records through a Pydantic Evals Dataset with the P03 scorer.

Usage (isolated environment, see docs/p03-scoring.md):
``uv run --frozen --project evaluation/p03/comparison/pydantic-evals python
evaluation/p03/comparison/pydantic-evals/run.py RECORDS OUTPUT``
"""

import json
import sys
import time
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))

from pydantic_evals import Case, Dataset  # noqa: E402
from pydantic_evals.evaluators import Evaluator, EvaluatorContext  # noqa: E402

from evaluation.p03.evaluator.scoring import load_key, score  # noqa: E402

KEY = load_key()


def recorded_report(inputs: dict[str, Any]) -> dict[str, Any]:
    """The candidate already ran; its recorded report is the task output."""
    return inputs["report"]


@dataclass
class IndependentVerdict(Evaluator):
    """Delegates to the evaluator-only scorer; Pydantic Evals only runs and reports."""

    def evaluate(self, ctx: EvaluatorContext) -> dict[str, Any]:
        verdict = json.loads(json.dumps(score(**ctx.inputs, key=KEY)))
        return {
            "status": verdict["status"],
            "verdict": json.dumps(verdict, sort_keys=True),
            **verdict.get("counts", {}),
        }


def main(records_path: Path, output: Path) -> None:
    records = json.loads(records_path.read_text())
    dataset = Dataset(
        name="p03-calibration-controls",
        cases=[Case(name=r["name"], inputs=r["submission"]) for r in records],
        evaluators=[IndependentVerdict()],
    )
    started = time.perf_counter()
    report = dataset.evaluate_sync(recorded_report, progress=False, max_concurrency=1)
    elapsed = time.perf_counter() - started
    produced = {}
    failures = [f.name for f in report.failures]
    for case in report.cases:
        produced[case.name] = json.loads(case.labels["verdict"].value)
    output.write_text(json.dumps(produced, sort_keys=True) + "\n")
    print(
        json.dumps(
            {
                "runner": "pydantic-evals",
                "version": version("pydantic-evals"),
                "cases": len(report.cases),
                "task_failures": failures,
                "evaluator_failures": sum(len(c.evaluator_failures) for c in report.cases),
                "evaluate_seconds": round(elapsed, 3),
            }
        )
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
