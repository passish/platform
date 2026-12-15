from switch_eval import evaluate

IDS = ["hasw-1", "hasw-2", "hasw-3"]
TS = "2026-12-15T11:00:00"


def hist(n_approvals: int) -> list[str]:
    base = ["-1:EXECUTION_STARTED:approval:" + TS, "1:TASK_SCHEDULED:effect:" + TS]
    return base + [f"-1:EVENT_RAISED:approve:{TS}"] * n_approvals


def row(i: str, step: str, attempts: int = 1, effects: int = 1) -> dict:
    return {"instance_id": i, "step": step, "attempts": attempts, "effects": effects}


def full_rows() -> list[dict]:
    return [row(i, s) for i in IDS for s in ("prepare", "commit")]


def failed(checks: list) -> list[str]:
    return [name for name, ok, _ in checks if not ok]


def test_all_accepted_once_with_single_effects_passes() -> None:
    checks, inconclusive = evaluate(IDS, {i: hist(1) for i in IDS}, full_rows())
    assert failed(checks) == []
    assert inconclusive == []


def test_one_of_three_accepted_fails_and_marks_rest_inconclusive() -> None:
    histories = {"hasw-1": hist(1), "hasw-2": hist(0), "hasw-3": hist(0)}
    rows = [row(i, "prepare") for i in IDS] + [row("hasw-1", "commit")]
    checks, inconclusive = evaluate(IDS, histories, rows)
    assert "every switch instance accepted its approval" in failed(checks)
    assert inconclusive == ["hasw-2", "hasw-3"]


def test_empty_records_cannot_pass() -> None:
    checks, _ = evaluate(IDS, {}, [])
    assert set(failed(checks)) >= {
        "every switch instance accepted its approval",
        "exactly one recorded approval per instance",
        "exactly one prepare effect per instance",
        "exactly one commit effect per approved instance",
    }


def test_no_instances_cannot_pass() -> None:
    checks, _ = evaluate([], {}, [])
    assert failed(checks)


def test_duplicate_approval_or_effect_fails() -> None:
    histories = {i: hist(1) for i in IDS} | {"hasw-2": hist(2)}
    rows = full_rows()
    rows[1] = row("hasw-1", "commit", attempts=2, effects=2)
    checks, _ = evaluate(IDS, histories, rows)
    assert "exactly one recorded approval per instance" in failed(checks)
    assert "exactly one commit effect per approved instance" in failed(checks)


def test_commit_without_recorded_approval_fails() -> None:
    histories = {i: hist(1) for i in IDS} | {"hasw-3": hist(0)}
    checks, _ = evaluate(IDS, histories, full_rows())
    assert "no commit attempt or effect without a recorded approval" in failed(checks)
