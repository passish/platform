// Test-only wire simulator of the #47 mission contract. No application entry
// imports this module; it is not the shop or booking acceptance application.
import { fingerprint } from "../store.svelte";

export const ORG = "00000000-0000-4000-8000-000000000001";
export const SHOP = "00000000-0000-4000-8000-000000000101";
export const BOOKING = "00000000-0000-4000-8000-000000000102";
export const ENV = "00000000-0000-4000-8000-0000000000e1";
const T0 = "2026-12-15T09:00:00Z";

type Json = Record<string, unknown>;
interface Mission {
  product: string;
  id: string;
  state: Json;
  plans: Json[];
  assignments: Json[];
  rounds: Json[];
  history: Json[];
}
export interface FixtureOptions {
  /** `restricted` is a product reader: reads only, organization budget withheld. */
  role?: "owner" | "reader" | "restricted" | "none";
  recovery?: boolean;
}

let sequence = 0;
const uuid = (prefix = "00000000-0000-4000-8000-") =>
  `${prefix}${String(++sequence).padStart(12, "0")}`;

function plan(revision: number): Json {
  return {
    revision,
    parent_revision: null,
    reason: "synthetic plan",
    tasks: [
      { task_id: "seed", max_attempts: 1, actions: [] },
      { task_id: "order", max_attempts: 2, actions: ["submit_order"] },
      { task_id: "verify", max_attempts: 1, actions: [] },
    ],
    edges: [
      { before: "seed", after: "order", kind: "sequential", condition: null },
      { before: "order", after: "verify", kind: "sequential", condition: null },
    ],
    reused_tasks: [],
  };
}
function assignment(mission: string, task: string, status: string): Json {
  return {
    schema_version: 1,
    assignment_id: uuid(),
    mission_id: mission,
    plan_revision: 1,
    task_id: task,
    operation_key: `${mission}:1:${task}`,
    kind: "regression",
    priority: "standard",
    capabilities: ["browser"],
    environment_id: ENV,
    estimate: { worker_slots: 1 },
    max_attempts: 2,
    deadline: "2026-12-15T10:00:00Z",
    enqueued_at: T0,
    generation: 1,
    status,
    delivery: status === "uncertain" ? "unknown" : "none",
    worker_id: status === "eligible" ? null : "w-shop",
    lease_expires_at: null,
    attempts: status === "eligible" ? 0 : 1,
    stop_requested: false,
    reason: null,
    expected_fingerprint: "fp-1",
    outcome: null,
  };
}

export function missionFixture(options: FixtureOptions = {}) {
  const role = { value: options.role ?? "owner" };
  const recovery = options.recovery ?? false;
  const requests: { method: string; path: string; body?: Json }[] = [];
  const recorded = new Map<
    string,
    { print: string; body: Json; status: number }
  >();
  const missions: Mission[] = [];
  const policies = new Map<string, Json>();

  function add(
    product: string,
    objective: string,
    state: string,
    tasks: Record<string, string | null> = {},
  ) {
    const id = uuid();
    const plans = state === "created" ? [] : [plan(1)];
    const mission: Mission = {
      product,
      id,
      plans,
      rounds: [],
      assignments: Object.entries(tasks)
        .filter(([, status]) => status)
        .map(([task, status]) => assignment(id, task, status!)),
      state: {
        schema_version: 1,
        revision: 3,
        state,
        objective,
        work_fingerprint: "1d64a5ea",
        limits: {},
        created_at: T0,
        origins: [
          {
            kind: "explicit",
            principal_id: "owner-1",
            request_key: "k",
            payload_fingerprint: "p",
          },
        ],
        plan_count: plans.length,
        approval: null,
        authorized_plan: null,
        approval_renewals: 0,
        blocked_from: null,
        reason: null,
        unknown_effect: Object.values(tasks).includes("uncertain"),
        recoveries: 0,
        evidence: "pending",
        cleanup: {
          status: "none",
          confirmation_ref: null,
          owner_id: null,
          retry_by: null,
        },
        repeats: null,
      },
      history: [],
    };
    for (let revision = 1; revision <= 3; revision++)
      mission.history.push(
        event(
          mission,
          revision,
          revision === 1 ? "create" : "submit_plan",
          null,
          state,
        ),
      );
    missions.push(mission);
    return mission;
  }
  function event(
    mission: Mission,
    revision: number,
    command: string,
    from: string | null,
    to: string,
  ): Json {
    return {
      schema_version: 1,
      event_id: uuid(),
      event_type: `mission.${command}`,
      organization_id: ORG,
      product_id: mission.product,
      mission_id: mission.id,
      revision,
      command,
      from_state: from,
      to_state: to,
      reason: null,
      actor_kind: "principal",
      actor_id: "owner-1",
      correlation_id: null,
      occurred_at: T0,
    };
  }
  const snapshot = (m: Mission) => ({
    schema_version: 1,
    organization_id: ORG,
    product_id: m.product,
    mission_id: m.id,
    state: structuredClone(m.state),
    plans: structuredClone(m.plans),
  });
  const view = (m: Mission) => ({
    schema_version: 1,
    mission: snapshot(m),
    admission: {
      work: {},
      work_fingerprint: "1d64a5ea",
      policy_id: null,
      policy_revision: null,
      admitted_at: T0,
    },
    tasks: ((m.plans.at(-1)?.tasks as Json[] | undefined) ?? []).map((task) => {
      const work = m.assignments.find((a) => a.task_id === task.task_id);
      const edges = (m.plans.at(-1)!.edges as Json[]).filter(
        (e) => e.after === task.task_id,
      );
      return {
        ...task,
        after: edges.map((e) => e.before),
        assignment_id: work?.assignment_id ?? null,
        status: work?.status ?? null,
        delivery: work?.delivery ?? null,
        generation: work?.generation ?? null,
        attempts: work?.attempts ?? null,
      };
    }),
    assignments: structuredClone(m.assignments),
    holds: [
      {
        reservation_id: "hold-1",
        assignment_id: null,
        purpose: "work",
        held: { worker_slots: 1 },
        used: {},
        expires_at: "2026-12-15T10:00:00Z",
        status: "active",
      },
    ],
    budget: {
      capacity: { worker_slots: 3, browser_slots: 3 },
      cleanup_reserve: {},
      reserved: { worker_slots: 1 },
      consumed: {},
      overrun: {},
    },
    recovery: {
      unknown_effect: m.state.unknown_effect,
      rounds: structuredClone(m.rounds),
    },
  });
  const reply = (value: unknown, status = 200) =>
    new Response(JSON.stringify(value), {
      status,
      headers: { "Content-Type": "application/json" },
    });
  const failure = (code: string, status: number, details: Json = {}) =>
    reply(
      {
        error: {
          code,
          message: "Synthetic contract outcome",
          details,
          request_id: "rid-synthetic",
        },
      },
      status,
    );
  const statuses: Record<string, number> = {
    forbidden: 403,
    not_found: 404,
    stale_revision: 409,
    request_conflict: 409,
    rejected: 409,
    unavailable: 503,
    invalid_input: 422,
  };
  class Failure extends Error {
    constructor(
      public code: string,
      public details: Json = {},
    ) {
      super(code);
    }
  }
  /** Request keys replay the recorded body for the same input and conflict otherwise. */
  function once(
    scope: string,
    key: string,
    input: Json,
    run: () => [Json, number],
  ): [Json, number] {
    const id = `${scope}:${key}`;
    const print = fingerprint(input);
    const prior = recorded.get(id);
    if (prior) {
      if (prior.print !== print)
        throw new Failure("request_conflict", { reason: "request_conflict" });
      return [structuredClone(prior.body), prior.status];
    }
    const [body, status] = run();
    recorded.set(id, { print, body: structuredClone(body), status });
    return [body, status];
  }
  function transition(
    m: Mission,
    command: string,
    to: string,
    extra: Json = {},
  ) {
    const from = m.state.state as string;
    m.state = {
      ...m.state,
      ...extra,
      state: to,
      revision: (m.state.revision as number) + 1,
    };
    m.history.push(event(m, m.state.revision as number, command, from, to));
  }
  function command(m: Mission, verb: string, body: Json): Json {
    if (body.expected_revision !== m.state.revision)
      throw new Failure("stale_revision", {
        reason: "stale_revision",
        detail: "x",
      });
    const state = m.state.state;
    const reject = () => {
      throw new Failure("rejected", {
        reason: "illegal_transition",
        detail: "x",
      });
    };
    const allowed: Record<string, [string, string]> = {
      pause: ["running", "paused"],
      resume: ["paused", "queued"],
      deny: ["awaiting_approval", "cancelling"],
    };
    if (verb in allowed) {
      if (state !== allowed[verb][0]) reject();
      transition(m, verb, allowed[verb][1]);
    } else if (verb === "cancel")
      transition(
        m,
        "cancel",
        m.state.unknown_effect ? "cancelling" : "cancelled",
        {
          reason: { code: "operator_request", detail: body.detail ?? "" },
        },
      );
    else if (verb === "approve") {
      if (state !== "awaiting_approval") reject();
      transition(m, "approve", "queued", {
        approval: {
          approver_id: "owner-1",
          plan_revision: body.plan_revision,
          permitted_actions: body.permitted_actions,
          expires_at: body.expires_at,
        },
        authorized_plan: body.plan_revision,
      });
    } else if (verb === "reconcile") {
      if (!recovery)
        throw new Failure("unavailable", {
          retryable: false,
          reason: "recovery_target_unconfigured",
        });
      const uncertain = m.assignments.filter((a) => a.status === "uncertain");
      if (!uncertain.length)
        throw new Failure("rejected", { reason: "illegal_transition" });
      for (const work of uncertain) {
        work.status = "completed";
        work.delivery = "delivered";
        m.rounds.push({
          round_id: uuid(),
          assignment_id: work.assignment_id,
          generation: 1,
          operation_key: work.operation_key,
          reconciler: "reconciler",
          started_at: T0,
          finished_at: T0,
          result: "present",
          fenced_through: 1,
          proof: "target_fenced",
          decision: "completed",
          detail: "lookup",
        });
      }
      transition(m, "reconcile", "running", { unknown_effect: false });
    }
    return {
      schema_version: 1,
      mission: snapshot(m),
      event_id: verb === "reconcile" ? null : uuid(),
    };
  }
  function policyStatus(id: string, body: Json): Json {
    const policy = policies.get(id);
    if (!policy) throw new Failure("not_found");
    if (body.expected_version !== policy.version)
      throw new Failure("stale_revision", {
        reason: "stale_revision",
        detail: "x",
      });
    if (body.status !== policy.status)
      policies.set(id, {
        ...policy,
        status: body.status,
        version: (policy.version as number) + 1,
      });
    // Revocation cancels missions that no remaining origin authorizes.
    if (body.status === "revoked")
      for (const m of missions) {
        const origins = m.state.origins as Json[];
        if (
          m.product === policy.product &&
          m.state.state !== "cancelled" &&
          origins.every((o) => o.kind === "policy" && o.policy_id === id)
        )
          m.state = {
            ...m.state,
            state: "cancelled",
            revision: (m.state.revision as number) + 1,
          };
      }
    return structuredClone(policies.get(id)!);
  }

  const fetcher: typeof fetch = async (input, init) => {
    const url = new URL(String(input), "http://mission.invalid");
    const method = init?.method ?? "GET";
    const body = init?.body
      ? (JSON.parse(String(init.body)) as Json)
      : undefined;
    requests.push({ method, path: url.pathname + url.search, body });
    const parts = url.pathname.split("/").filter(Boolean).slice(2);
    try {
      if (
        role.value === "none" ||
        parts[0] !== "organizations" ||
        parts[1] !== ORG
      )
        throw new Failure("not_found");
      const product = parts[3];
      if (product !== SHOP && product !== BOOKING)
        throw new Failure("not_found");
      const rest = parts.slice(4);
      const write = method !== "GET";
      if (write && rest[0] !== "mission-previews" && role.value !== "owner")
        throw new Failure("forbidden");
      if (rest[0] === "operations")
        return reply({
          schema_version: 1,
          budget: {
            organization:
              role.value === "restricted"
                ? null
                : {
                    capacity: { worker_slots: 6 },
                    cleanup_reserve: { worker_slots: 1 },
                    reserved: {},
                    consumed: {},
                    overrun: {},
                  },
            product: null,
          },
          workers: [
            {
              worker_id: product === SHOP ? "w-shop" : "w-booking",
              capabilities: ["browser"],
              enabled: true,
              liveness: null,
            },
          ],
          environments: [
            {
              environment_id: ENV,
              target_revision: "r7",
              fingerprint: "fp-1",
              ready: true,
              valid_until: "2026-12-16T09:00:00Z",
            },
          ],
          unavailable:
            role.value === "restricted"
              ? ["worker_liveness_untracked", "organization_budget_restricted"]
              : ["worker_liveness_untracked"],
        });
      if (rest[0] === "mission-previews") {
        if (role.value !== "owner") throw new Failure("forbidden");
        const work = body!.work as Json;
        if (!work.objective)
          throw new Failure("invalid_input", {
            fields: [{ path: "/work/objective", reason: "required" }],
          });
        return reply({
          schema_version: 1,
          outcome: "created",
          reason: null,
          work_fingerprint: "1d64a5ea",
          coalesce_with: null,
          estimate: work.estimate,
          blocked: work.environment_id === ENV ? [] : ["environment_not_ready"],
        });
      }
      if (rest[0] === "mission-queue")
        return reply({
          items: missions
            .filter((m) => m.product === product)
            .flatMap((m) =>
              m.assignments
                .filter((a) =>
                  ["eligible", "claimed", "uncertain"].includes(
                    a.status as string,
                  ),
                )
                .map((a) => ({ mission_state: m.state.state, assignment: a })),
            ),
          next_cursor: null,
        });
      if (rest[0] === "policies") {
        if (rest.length === 1)
          return reply({
            items: [...policies.values()].filter((p) => p.product === product),
          });
        const id = decodeURIComponent(rest[1]);
        if (rest[2] === "status") {
          const [result, status] = once(
            `${product}:policy:${id}`,
            body!.request_key as string,
            { ...body, request_key: undefined },
            () => [policyStatus(id, body!), 200],
          );
          return reply(result, status);
        }
        const policy = policies.get(id);
        if (!policy || policy.product !== product)
          throw new Failure("not_found");
        return reply(policy);
      }
      if (rest[0] !== "missions") throw new Failure("not_found");
      if (rest.length === 1 && method === "POST") {
        const [result, status] = once(
          `${product}:create`,
          body!.request_key as string,
          { ...body, request_key: undefined },
          () => {
            const m = add(
              product,
              (body!.work as Json).objective as string,
              "created",
            );
            return [
              {
                schema_version: 1,
                outcome: "created",
                reason: null,
                work_fingerprint: "1d64a5ea",
                mission: snapshot(m),
                event_id: uuid(),
              },
              201,
            ];
          },
        );
        return reply(result, status);
      }
      if (rest.length === 1) {
        const states = url.searchParams.getAll("state");
        return reply({
          items: missions
            .filter(
              (m) =>
                m.product === product &&
                (!states.length || states.includes(m.state.state as string)),
            )
            .map((m) => ({
              mission_id: m.id,
              revision: m.state.revision,
              state: m.state.state,
              objective: m.state.objective,
              created_at: T0,
              origins: ["explicit"],
              reason: m.state.reason,
              unknown_effect: m.state.unknown_effect,
              evidence: m.state.evidence,
              plan_revision: m.plans.length ? 1 : null,
            })),
          next_cursor: null,
        });
      }
      const mission = missions.find(
        (m) => m.id === rest[1] && m.product === product,
      );
      if (!mission) throw new Failure("not_found");
      if (rest.length === 2) return reply(view(mission));
      if (rest[2] === "history") {
        const after = Number(url.searchParams.get("after_revision") ?? 0);
        return reply({
          items: mission.history.filter((e) => (e.revision as number) > after),
          next_after_revision: null,
        });
      }
      if (rest[2] === "activity")
        return reply({
          items: [
            {
              position: 1,
              event_type: "admission",
              detail: { outcome: "created" },
              recorded_at: T0,
            },
          ],
          next_after: null,
        });
      const [result, status] = once(
        `${product}:${rest[2]}:${mission.id}`,
        body!.request_key as string,
        { ...body, request_key: undefined },
        () => [command(mission, rest[2], body!), 200],
      );
      return reply(result, status);
    } catch (error) {
      if (error instanceof Failure)
        return failure(error.code, statuses[error.code] ?? 500, error.details);
      throw error;
    }
  };

  return {
    fetcher,
    requests,
    missions,
    policies,
    role,
    add,
    snapshot,
    view,
    addPolicy(product: string, id: string, status = "disabled") {
      const policy = {
        schema_version: 1,
        product,
        policy_id: id,
        owner_id: "owner-1",
        revision: 1,
        version: 1,
        status,
        terms: { mode: "preauthorized" },
        next_evaluation_at: null,
        last_admitted_at: null,
      };
      policies.set(id, policy);
      return policy;
    },
    /** Another owner's change, outside this browser. */
    bump(mission: Mission) {
      mission.state = {
        ...mission.state,
        revision: (mission.state.revision as number) + 1,
      };
    },
  };
}
