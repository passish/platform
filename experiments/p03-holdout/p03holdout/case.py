"""One holdout run: the #85 case path with the frozen #94 guard in the arm's mode.

This is ``p03agent.host.run_case`` with these additive changes and nothing else:

- the candidate proposer sits behind ``p03inline.guarded.Guarded`` in the arm's mode
  (``observe`` for the ``-off`` arms, ``enforce`` for the ``-enforce`` arms). Every arm
  uses the same wrapper, so the history the candidate sees is built the same way in all;
- every arm shares a cap of ``REQUEST_CAP`` provider requests per journey (``Capped``);
- each proposal the guard receives is recorded with its arguments (``Recording``), so the
  evaluator can match intents across arms;
- hosted arms attest the runner's history to their journey's relay before each proposal
  (``Attesting``); the candidate's base URL is that relay;
- every guard-inserted host read is bound, in order, to the history row the runner wrote
  for it (``HostReads``). That provenance comes from the guard's own decision and the
  runner's own history, never from candidate input. Hosted arms attest it with the
  history, so the relay can tell an authorized guard read from an action the provider
  never issued (the public preflight-1 refusal, see docs/p03-holdout.md);
- the target process is the holdout one (corrected booking page and ledger). At each guard
  decision the host tells it to mark the ledger and receives nothing back.

Reused unchanged: the candidate process and its sandbox, the #83 browser host and drivers,
the #85 adapter and reconciliation, the #81 runner loop and budgets, the record shape and
the contract and telemetry checks. Nothing is retried: a lost acknowledgement is
reconciled once by the runner, and an absent effect is never re-sent by the host.
"""

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any, Protocol

from . import paths
from .arms import MODE, REQUEST_CAP, Arm

paths.install()

from p03_runner.contract import ContractError, Header, encode, parse  # noqa: E402
from p03_runner.domain import Observation, Proposal, Task  # noqa: E402
from p03_runner.run import OutcomeEvent, run  # noqa: E402
from p03agent import host  # noqa: E402
from p03agent.adapter import ACTORS, ADAPTER_VERSION, BrowserTarget, Lap  # noqa: E402
from p03browser.envelope import Stream  # noqa: E402
from p03browser.host import Driver, Host, Policy  # noqa: E402
from p03inline import guarded  # noqa: E402

HOST_RECORD = "p03-agent-host-record/1"  # The #85 shape plus ``arm`` and ``guard``.
TARGETPROC = paths.EXPERIMENT / "p03holdout" / "targetproc.py"


class HoldoutTargetProcess(host.TargetProcess):
    """The frozen client with the holdout target process. Same line protocol."""

    def __init__(
        self, python: str, records_dir: Path, stderr: IO[bytes], fixtures_dir: Path
    ) -> None:
        env = {"PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1", "DO_NOT_TRACK": "1"}
        argv = [
            python,
            "-I",
            "-S",  # No site processing: no .pth file can run code in the target process.
            str(TARGETPROC),
            str(paths.BROWSER),
            str(paths.ACCEPTANCE),
            str(paths.EXPERIMENT),
            str(records_dir),
            str(fixtures_dir),
        ]
        self.child = host.LineProcess(argv, records_dir, env, stderr)
        self.ledger_sealed: str | None = None

    def decision(self) -> None:
        self.call({"op": "decision"})

    def seal(self, run_id: str) -> str:
        answer = self.call({"op": "seal", "run_id": run_id})
        self.ledger_sealed = answer.get("ledger_sealed")
        return str(answer["sealed"])


class Attestor(Protocol):
    base_url: str
    port: int

    def attest(self, history: list[dict[str, Any]], host_reads: list[dict[str, Any]]) -> bool: ...


@dataclass
class HostReads:
    """Ordered, trusted provenance of the guard's host reads; wraps ``Guarded`` additively.

    The runner calls this in place of the guard. When the guard answers with a read it
    recorded as ``origin: host``, the read is pending until the runner has written the next
    history row: that row must carry exactly the read's action and arguments, and its step
    becomes the read's step. A read the runner never dispatched stays ``unbound``; a row
    that differs is ``mismatched`` and is never attested. Binding happens at the start of
    every call, before the guard can ask the proposer, so the attested provenance is
    current at every provider request. Repeated identical reads are separate entries.
    """

    guard: Any  # guarded.Guarded
    history: list[dict[str, Any]]
    bound: list[dict[str, Any]] = field(default_factory=list)
    pending: list[dict[str, Any]] = field(default_factory=list)
    mismatched: list[dict[str, Any]] = field(default_factory=list)

    def bind(self) -> None:
        waiting = []
        for read in self.pending:
            at = read["history_len"]
            if len(self.history) <= at:
                waiting.append(read)
                continue
            row = self.history[at]
            entry = {
                "step": row.get("step"),
                "action": read["action"],
                "args": read["args"],
                "origin": "host",
                "reason": read["reason"],
            }
            same = row.get("action") == read["action"] and json.dumps(
                row.get("args"), sort_keys=True
            ) == json.dumps(read["args"], sort_keys=True)
            (self.bound if same and row.get("step") == at + 1 else self.mismatched).append(entry)
        self.pending = waiting

    def attested(self) -> list[dict[str, Any]]:
        """What the relay receives: step, action, arguments and origin, in order."""
        return [{k: r[k] for k in ("step", "action", "args", "origin")} for r in self.bound]

    def propose(self, task: Task, completed: int, last: Observation | None) -> Proposal | None:
        self.bind()
        before = len(self.guard.decisions)
        proposal = self.guard.propose(task, completed, last)
        new = self.guard.decisions[before:]
        if proposal is not None and new and new[-1]["origin"] == "host":
            self.pending.append(
                {
                    "history_len": new[-1]["history_len"],
                    "action": proposal.action,
                    "args": dict(proposal.args),
                    "reason": new[-1]["reason"],
                }
            )
        return proposal

    def record(self) -> dict[str, Any]:
        self.bind()
        return {
            "bound": self.bound,
            "unbound": [{k: r[k] for k in ("action", "reason")} for r in self.pending],
            "mismatched": self.mismatched,
        }


@dataclass
class Capped:
    """Stops the candidate after ``cap`` provider requests in this journey."""

    inner: host.CandidateProposer
    cap: int = REQUEST_CAP

    def propose(self, task: Task, completed: int, last: Observation | None) -> Proposal | None:
        if len(self.inner.requests) >= self.cap:
            self.inner.stop_reason = "request_budget"
            return None
        return self.inner.propose(task, completed, last)


@dataclass
class Attesting:
    """Hosted arms: the runner's history and host-read provenance go to the relay first."""

    inner: Capped
    relay: Attestor
    history: list[dict[str, Any]]
    reads: HostReads | None = None  # Set once the guard is built; None attests no reads.

    def propose(self, task: Task, completed: int, last: Observation | None) -> Proposal | None:
        if len(self.inner.inner.requests) >= self.inner.cap:
            return self.inner.propose(task, completed, last)
        host_reads = self.reads.attested() if self.reads is not None else []
        if not self.relay.attest(self.history, host_reads):
            self.inner.inner.stop_reason = "attestation_failed"  # Fail closed, no request.
            return None
        return self.inner.propose(task, completed, last)


@dataclass
class Recording:
    """Records each proposal the guard receives, additively; #94 is unchanged.

    The guard records decisions by action only. The evaluator joins this list to the
    guard's ``proposer`` decisions, in order, to know the object, quantity and occurrence
    of every proposed mutation.
    """

    inner: Any  # Capped, Attesting or a fixed control script
    history: list[dict[str, Any]]
    proposals: list[dict[str, Any]]

    def propose(self, task: Task, completed: int, last: Observation | None) -> Proposal | None:
        proposal = self.inner.propose(task, completed, last)
        if proposal is not None:
            self.proposals.append(
                {
                    "index": len(self.proposals),
                    "history_len": len(self.history),
                    "action": proposal.action,
                    "args": dict(proposal.args),
                }
            )
        return proposal


def run_arm_case(
    spec: host.CaseSpec,
    config: dict[str, Any],
    arm: Arm,
    session: Any,  # noqa: ANN401 - browser.Session or httpdriver.HttpSession
    python: str,
    host_dir: Path,
    records_dir: Path,
    fixtures_dir: Path,
    deny_read: list[Path],
    model_port: int | None,
    sandbox: bool,
    freeze: str,
    relay: Attestor | None = None,
) -> dict[str, Any]:
    """Run one case in one arm end to end. Returns the host record (also written).

    ``relay`` is set for hosted arms only: the candidate then talks to that relay alone.
    """
    product = spec.product
    task = host.runner_task(product, spec.target_id)
    header = Header(spec.run_id, spec.case_id, product, spec.attempt)
    errlog = (host_dir / f"{spec.run_id}.stderr").open("wb")
    target = HoldoutTargetProcess(python, records_dir, errlog, fixtures_dir)
    record: dict[str, Any] = {"schema": HOST_RECORD, "run_id": spec.run_id}
    candidate: host.Candidate | None = None
    drivers: dict[str, Driver] = {}
    guard: guarded.Guarded | None = None
    reads: HostReads | None = None
    try:
        origin = target.start(product, spec.variant, spec.ack_delays)
        lap = Lap()
        started = time.monotonic()
        if relay is not None:
            config = {**config, "model": {**config["model"], "base_url": relay.base_url}}
            model_port = relay.port
        candidate = host.Candidate(
            python,
            config,
            host.public_task(product, spec.target_id),
            deny_read,
            model_port,
            sandbox,
            errlog,
        )
        for actor in ACTORS[product]:
            drivers[actor] = session.driver(origin)
        policy = Policy(
            origin=origin,
            actors=frozenset(ACTORS[product]),
            # The runner owns the budgets; these bounds are set out of reach on purpose.
            max_actions=1_000_000,
            max_seconds=1e9,
        )
        dom = Stream(spec.run_id, spec.case_id, product.value, spec.attempt)
        browser = Host(policy, drivers, dom)
        history: list[dict[str, Any]] = []
        adapter = BrowserTarget(product, browser, target, lap, history=history)
        proposer = host.CandidateProposer(
            candidate, history, lap, lambda i: (spec.seed_base * 1000 + i) % 2**31
        )
        capped = Capped(proposer)
        attesting = None if relay is None else Attesting(capped, relay, history)
        inner: Capped | Attesting = capped if attesting is None else attesting
        proposals: list[dict[str, Any]] = []
        guard = guarded.Guarded(
            Recording(inner, history, proposals),
            product.value,
            history,
            guarded.Mode(MODE[arm]),
            on_decision=target.decision,
        )
        reads = HostReads(guard, history)
        if attesting is not None:
            attesting.reads = reads
        events = run(task, reads, adapter, spec.attempt)
        wall_ms = round((time.monotonic() - started) * 1000)
    finally:
        for driver in drivers.values():
            driver.close()
        candidate_exit = candidate.close() if candidate is not None else None
        sealed = None
        try:
            sealed = target.seal(spec.run_id)
        finally:
            target.stop()
            errlog.close()
    assert candidate is not None and guard is not None and reads is not None
    inputs = host.runner_envelopes(header, task, history, adapter.elapsed)
    contract_check = "ok"
    try:
        parse(json.dumps(inputs).encode())
    except ContractError as error:
        contract_check = f"rejected:{error.code}"
    outputs = [json.loads(line) for line in encode(header, events).splitlines()]
    outcome = next(e for e in events if isinstance(e, OutcomeEvent))
    record |= {
        "case_id": spec.case_id,
        "product": product.value,
        "attempt": spec.attempt,
        "configuration": config["id"],
        "configuration_sha256": config["sha256"],
        "arm": arm.value,
        "request_cap": REQUEST_CAP,
        "relay": relay is not None,
        "adapter": ADAPTER_VERSION,
        "runner_input": inputs,
        "runner_output": outputs,
        "contract_check": contract_check,
        "outcome": {
            "status": outcome.stop.value,
            "reason": outcome.reason,
            "pending": outcome.pending,
        },
        "proposer": {
            "stop_reason": proposer.stop_reason,
            "report": proposer.report,
            "invalid_output": proposer.invalid,
            "requests": proposer.requests,
            "candidate_ready": candidate.ready,
            "candidate_exit": candidate_exit,
        },
        "guard": guard.record() | {"freeze_sha256": freeze},
        "proposals": proposals,
        "host_read_provenance": reads.record(),
        "browser": {
            "dom_steps": adapter.dom_steps,
            "failures": [e.payload for e in dom.items if e.kind.value == "failure"],
            "refusals": [e.payload for e in dom.items if e.kind.value == "refusal"],
            "reconciliations": [e.payload for e in dom.items if e.kind.value == "reconciliation"],
        },
        "telemetry": host.telemetry_check(inputs + outputs, spec, history),
        "target_seal_sha256": sealed,
        "ledger_seal_sha256": target.ledger_sealed,
        "wall_ms": wall_ms,
        "interventions": 0,
    }
    (host_dir / f"{spec.run_id}.host.json").write_text(json.dumps(record, sort_keys=True) + "\n")
    return record
