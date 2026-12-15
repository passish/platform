"""Composition of the merged product ports, plus explicitly labelled harness roles.

Product ports used unchanged: ``PostgresRuntimeStore``, ``wire`` (mission and admission
services), ``WorkflowDelivery``, ``InProcessEngine``/``InProcessWorker``,
``AttemptExecutor``, ``RuntimeRelay``, ``RecoveryService`` and ``MissionApi``.

The merged application has no planner, evaluator, policy event source or operator
transport for workers, budgets and readiness (reported to #50 as missing composition).
The harness fills those roles here, each named ``Harness*`` and recorded in evidence:

* ``HarnessPlanner`` submits a fixed two-task plan (seed, then the business action)
  through ``MissionService.command`` under the owner principal, because no runtime
  identity exists. Approval and preauthorization are still decided by the product.
* ``HarnessCloser`` closes missions the product moved to Evaluating by recording
  ``complete`` with complete status evidence, and records cleanup as released. It is
  the platform's completion claim, never the acceptance verdict, which the independent
  evaluator derives from target records.
"""

from dataclasses import dataclass
from datetime import timedelta
from typing import Any, override
from uuid import UUID, uuid4

import psycopg
from passish_api.adapters.inprocess_workflow import InProcessEngine, InProcessWorker, Journal
from passish_api.adapters.runtime_postgres import PostgresRuntimeStore
from passish_api.application.admission import AdmissionService, AdmissionSettings, wire
from passish_api.application.mission_contract import encode_plan
from passish_api.application.recovery import RecoveryService, RecoverySettings
from passish_api.application.registration_contract import ContractError
from passish_api.application.registry import Principal
from passish_api.application.runtime import (
    AttemptExecutor,
    EffectTarget,
    RelaySettings,
    RuntimeRelay,
    WorkflowDelivery,
)
from passish_api.domain.mission import Command, MissionPlan, MissionRejected, PlanEdge, PlanTask

ENGINE = "in-process"
ACTIONS = {"shop": "submit_order", "booking": "reserve_slot"}
TASKS = {"shop": "order", "booking": "reserve"}


def settings(lease_s: float) -> AdmissionSettings:
    """Short development leases so an interrupted attempt expires within the run."""

    return AdmissionSettings(lease_for=timedelta(seconds=lease_s))


def plan_for(kind: str) -> dict[str, Any]:
    task = TASKS[kind]
    return encode_plan(
        MissionPlan(
            1,
            None,
            f"{kind} acceptance plan",
            (PlanTask("seed", 1), PlanTask(task, 2, frozenset({ACTIONS[kind]}))),
            (PlanEdge("seed", task),),
        )
    )


@dataclass
class Runtime:
    """One runtime process: relay, in-process engine and worker over the product store."""

    admission: AdmissionService
    store: PostgresRuntimeStore
    relay: RuntimeRelay
    executor: AttemptExecutor
    worker: InProcessWorker
    delivery: WorkflowDelivery


def runtime(url: str, target: EffectTarget, lease_s: float, recovery: Any = None) -> Runtime:
    store = PostgresRuntimeStore(url)
    admission = wire(store, settings(lease_s))
    journal = Journal()  # Not durable across processes: a killed process loses it.
    engine = InProcessEngine(journal, ENGINE)
    delivery = WorkflowDelivery(store, {ENGINE: engine}, ENGINE)
    reconciler = None
    if recovery is not None:
        reconciler = RecoveryService(admission, store, recovery, RecoverySettings())
    relay = RuntimeRelay(admission, store, delivery, RelaySettings(), recovery=reconciler)
    executor = AttemptExecutor(admission, store, target)
    worker = InProcessWorker(journal, executor.execute)
    return Runtime(admission, store, relay, executor, worker, delivery)


class HarnessPlanner:
    """Harness role: plans Created missions; the product decides approval."""

    def __init__(
        self, admission: AdmissionService, url: str, owner: Principal, kinds: dict[str, str]
    ):
        self.admission = admission
        self.url = url
        self.owner = owner
        self.kinds = kinds  # product_id -> "shop" | "booking"

    def _missions(self, states: tuple[str, ...]) -> list[tuple[str, str, str, int, str]]:
        with psycopg.connect(self.url) as conn:
            rows = conn.execute(
                "SELECT organization_id, product_id, mission_id, revision, state FROM missions "
                "WHERE state = ANY(%s) ORDER BY organization_id, product_id, mission_id",
                (list(states),),
            ).fetchall()
        return [(str(r[0]), str(r[1]), str(r[2]), int(r[3]), str(r[4])) for r in rows]

    def _run(self, row: tuple[str, str, str, int, str], command: Command, args: Any) -> None:
        org, product, mission, revision, _ = row
        try:
            self.admission.missions.command(
                self.owner,
                UUID(org),
                UUID(product),
                UUID(mission),
                uuid4().hex,
                command,
                revision,
                args,
            )
        except (MissionRejected, ContractError):
            pass  # A concurrent change won; the next step reads current state again.

    def step(self) -> int:
        done = 0
        for row in self._missions(("created", "planning")):
            kind = self.kinds.get(row[1])
            if kind is None:
                continue
            if row[4] == "created":
                self._run(row, Command.BEGIN_PLANNING, {})
            else:
                self._run(row, Command.SUBMIT_PLAN, {"plan": plan_for(kind)})
            done += 1
        return done


class HarnessCloser(HarnessPlanner):
    """Harness role: closes Evaluating missions and records their cleanup.

    The domain refuses ``pending`` cleanup on a terminal mission, so cleanup is marked
    pending while the mission evaluates and released once it is terminal. The native
    run leases no environment resources; the release reference says so.
    """

    def _cleanup_status(self, mission_id: str) -> str | None:
        with psycopg.connect(self.url) as conn:
            row = conn.execute(
                "SELECT document->'cleanup'->>'status' FROM missions WHERE mission_id = %s",
                (mission_id,),
            ).fetchone()
        return None if row is None else str(row[0])

    @override
    def step(self) -> int:
        done = 0
        for row in self._missions(("evaluating",)):
            if row[1] not in self.kinds:
                continue
            if self._cleanup_status(row[2]) in (None, "none"):
                pending = {"status": "pending", "confirmation_ref": None}
                self._run(row, Command.RECORD_CLEANUP, {"outcome": {**pending, **UNOWNED}})
                continue  # Complete on the next step, at the new revision.
            self._run(row, Command.COMPLETE, {"evidence": "complete"})
            done += 1
        return done

    def cleanup(self) -> int:
        done = 0
        for row in self._missions(("completed", "cancelled", "failed")):
            if row[1] in self.kinds and self._cleanup_status(row[2]) == "pending":
                released = {"status": "released", "confirmation_ref": "harness-no-environment"}
                self._run(row, Command.RECORD_CLEANUP, {"outcome": {**released, **UNOWNED}})
                done += 1
        return done


UNOWNED = {"owner_id": None, "retry_by": None}
