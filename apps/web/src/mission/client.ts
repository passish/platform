// Typed, fail-closed browser client for the #47 mission REST contract (docs/mission-api.md).
// Every response is checked against the requested organization, product and mission
// before it reaches view state. Additive properties are tolerated; malformed bodies,
// foreign scopes and unknown error codes become `invalid_response`.

export type MissionState =
  | "created"
  | "planning"
  | "awaiting_approval"
  | "queued"
  | "running"
  | "paused"
  | "blocked"
  | "recovering"
  | "evaluating"
  | "cancelling"
  | "completed"
  | "failed"
  | "cancelled";
export const missionStates: readonly MissionState[] = [
  "created",
  "planning",
  "awaiting_approval",
  "queued",
  "running",
  "paused",
  "blocked",
  "recovering",
  "evaluating",
  "cancelling",
  "completed",
  "failed",
  "cancelled",
];
export const terminalStates: readonly MissionState[] = [
  "completed",
  "failed",
  "cancelled",
];
export type PolicyStatus = "disabled" | "enabled" | "suspended" | "revoked";
export type PolicyControl = Exclude<PolicyStatus, "disabled">;
export type Resources = Record<string, number>;

export interface Reason {
  code: string;
  detail: string;
}
export interface Approval {
  approver_id: string;
  plan_revision: number;
  permitted_actions: string[];
  expires_at: string;
}
export interface Cleanup {
  status: "none" | "pending" | "released" | "unresolved";
  confirmation_ref: string | null;
  owner_id: string | null;
  retry_by: string | null;
}
export interface Origin {
  kind: "explicit" | "policy";
  principal_id?: string;
  policy_id?: string;
  policy_revision?: number;
}
export interface PlanDto {
  revision: number;
  parent_revision: number | null;
  reason: string;
  tasks: { task_id: string; max_attempts: number; actions: string[] }[];
  edges: {
    before: string;
    after: string;
    kind: "sequential" | "conditional";
    condition: string | null;
  }[];
  reused_tasks: string[];
}
export interface MissionStateDto {
  revision: number;
  state: MissionState;
  objective: string;
  work_fingerprint: string;
  created_at: string;
  origins: Origin[];
  plan_count: number;
  approval: Approval | null;
  authorized_plan: number | null;
  approval_renewals: number;
  blocked_from: MissionState | null;
  reason: Reason | null;
  unknown_effect: boolean;
  recoveries: number;
  evidence: "pending" | "complete" | "incomplete";
  cleanup: Cleanup;
  repeats: string | null;
}
export interface Snapshot {
  schema_version: 1;
  organization_id: string;
  product_id: string;
  mission_id: string;
  state: MissionStateDto;
  plans: PlanDto[];
}
export interface TaskView {
  task_id: string;
  max_attempts: number;
  actions: string[];
  after: string[];
  assignment_id: string | null;
  status: string | null;
  delivery: string | null;
  generation: number | null;
  attempts: number | null;
}
export interface AssignmentDto {
  assignment_id: string;
  mission_id: string;
  plan_revision: number;
  task_id: string;
  status: string;
  delivery: string;
  generation: number;
  attempts: number;
  worker_id: string | null;
  lease_expires_at: string | null;
  stop_requested: boolean;
  reason: string | null;
  outcome: string | null;
  enqueued_at: string;
  priority: string;
  kind: string;
}
export interface Hold {
  reservation_id: string;
  assignment_id: string | null;
  purpose: string;
  held: Resources;
  used: Resources;
  expires_at: string;
  status: string;
}
export interface Account {
  capacity: Resources;
  cleanup_reserve: Resources;
  reserved: Resources;
  consumed: Resources;
  overrun: Resources;
}
export interface RoundDto {
  round_id: string;
  assignment_id: string;
  generation: number;
  operation_key: string;
  reconciler: string;
  started_at: string;
  finished_at: string | null;
  result: string | null;
  fenced_through: number | null;
  proof: string | null;
  decision: string | null;
  detail: string | null;
}
export interface MissionView {
  schema_version: 1;
  mission: Snapshot;
  admission: {
    work_fingerprint: string;
    policy_id: string | null;
    policy_revision: number | null;
    admitted_at: string;
  } | null;
  tasks: TaskView[];
  assignments: AssignmentDto[];
  holds: Hold[];
  budget: Account | null;
  recovery: { unknown_effect: boolean; rounds: RoundDto[] };
}
export interface Summary {
  mission_id: string;
  revision: number;
  state: MissionState;
  objective: string;
  created_at: string;
  origins: string[];
  reason: Reason | null;
  unknown_effect: boolean;
  evidence: string;
  plan_revision: number | null;
}
export interface QueueItem {
  mission_state: MissionState;
  assignment: AssignmentDto;
}
export interface HistoryEvent {
  event_id: string;
  event_type: string;
  mission_id: string;
  revision: number;
  command: string;
  from_state: MissionState | null;
  to_state: MissionState;
  reason: Reason | null;
  actor_kind: string;
  actor_id: string;
  occurred_at: string;
}
export interface ActivityEntry {
  position: number;
  event_type: string;
  detail: unknown;
  recorded_at: string;
}
export interface Preview {
  outcome: string;
  reason: string | null;
  work_fingerprint: string;
  coalesce_with: string | null;
  estimate: Resources;
  blocked: string[];
}
export interface Admission {
  outcome: string;
  reason: string | null;
  work_fingerprint: string;
  mission: Snapshot | null;
  event_id: string | null;
}
export interface CommandResult {
  mission: Snapshot;
  event_id: string | null;
}
export interface PolicyDto {
  policy_id: string;
  owner_id: string;
  revision: number;
  version: number;
  status: PolicyStatus;
  terms: Record<string, unknown>;
  next_evaluation_at: string | null;
  last_admitted_at: string | null;
}
export interface Worker {
  worker_id: string;
  capabilities: string[];
  enabled: boolean;
  liveness: string | null;
}
export interface Readiness {
  environment_id: string;
  target_revision: string;
  fingerprint: string;
  ready: boolean;
  valid_until: string;
}
export interface ProductStatus {
  budget: Record<string, Account | null>;
  workers: Worker[];
  environments: Readiness[];
  unavailable: string[];
}
export interface CursorPage<T> {
  items: T[];
  next_cursor: string | null;
}
export interface Field {
  path: string;
  reason: "required" | "invalid_format" | "out_of_range" | "unknown_field";
  detail?: string;
}

const messages = {
  unauthenticated: "Authentication is required. Reconnect your session.",
  forbidden:
    "You do not have permission for this mission operation. Owners change missions and policies.",
  not_found: "This mission data is unavailable in the selected scope.",
  invalid_input: "The request is invalid. Check the highlighted fields.",
  stale_revision:
    "The record changed since you read it. Your input is kept; read the current state, then decide again.",
  request_conflict:
    "This request key was already used with different input. Your input is kept; submit it as a new request.",
  rejected: "The command was rejected in the current state.",
  unavailable:
    "The mission service is unavailable or the outcome is unknown. Your input and request key are kept; read the current state before retrying.",
  invalid_response:
    "The mission service returned an invalid response. Read the current state before continuing.",
} as const;
export type ErrorCode = keyof typeof messages;
export class MissionError extends Error {
  constructor(
    public code: ErrorCode,
    public reason = "",
    public fields: Field[] = [],
    public retryable = false,
  ) {
    super(
      code === "unavailable" && reason
        ? "This capability is not configured for this deployment. Nothing was changed."
        : messages[code],
    );
  }
  /**
   * The server may have applied the change, so the same key must be reused on
   * retry. An `unavailable` answer naming a reason (an unconfigured capability)
   * is a definitive refusal that recorded nothing.
   */
  get ambiguous() {
    return (
      (this.code === "unavailable" && !this.reason) ||
      this.code === "invalid_response"
    );
  }
}

const object = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);
const uuidPattern =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
export const isUuid = (value: unknown): value is string =>
  typeof value === "string" && uuidPattern.test(value);
const text = (value: unknown): value is string =>
  typeof value === "string" && value.length > 0;
const count = (value: unknown, minimum = 0): value is number =>
  typeof value === "number" && Number.isSafeInteger(value) && value >= minimum;
const time = (value: unknown): value is string =>
  typeof value === "string" &&
  /^\d{4}-\d\d-\d\dT[^Z+]*(?:Z|\+00:00)$/.test(value) &&
  Number.isFinite(Date.parse(value));
const optional = <T>(value: unknown, check: (v: unknown) => v is T) =>
  value === null || check(value);
const strings = (value: unknown): value is string[] =>
  Array.isArray(value) && value.every((item) => typeof item === "string");
const resources = (value: unknown): value is Resources =>
  object(value) && Object.values(value).every((amount) => count(amount));
const state = (value: unknown): value is MissionState =>
  missionStates.includes(value as MissionState);
function invalid(): never {
  throw new MissionError("invalid_response");
}
function require(condition: boolean): asserts condition {
  if (!condition) invalid();
}

function parseReason(value: unknown): Reason | null {
  if (value === null) return null;
  require(
    object(value) && text(value.code) && typeof value.detail === "string",
  );
  return value as unknown as Reason;
}
function parsePlan(value: unknown): PlanDto {
  require(
    object(value) &&
      count(value.revision, 1) &&
      optional(value.parent_revision, (v): v is number => count(v, 1)) &&
      typeof value.reason === "string" &&
      Array.isArray(value.tasks) &&
      Array.isArray(value.edges) &&
      strings(value.reused_tasks),
  );
  const plan = value as Record<string, unknown> & {
    tasks: unknown[];
    edges: unknown[];
  };
  for (const task of plan.tasks)
    require(
      object(task) &&
        text(task.task_id) &&
        count(task.max_attempts, 1) &&
        strings(task.actions),
    );
  const ids = new Set(plan.tasks.map((task) => (task as TaskView).task_id));
  for (const edge of plan.edges)
    require(
      object(edge) &&
        ids.has(edge.before as string) &&
        ids.has(edge.after as string) &&
        (edge.kind === "sequential" || edge.kind === "conditional") &&
        optional(edge.condition, text),
    );
  return value as unknown as PlanDto;
}
export function parseSnapshot(
  value: unknown,
  organization: string,
  product: string,
  mission?: string,
): Snapshot {
  require(
    object(value) &&
      value.schema_version === 1 &&
      value.organization_id === organization &&
      value.product_id === product &&
      isUuid(value.mission_id) &&
      (mission === undefined || value.mission_id === mission) &&
      object(value.state) &&
      Array.isArray(value.plans),
  );
  const snapshot = value as Record<string, unknown> & {
    state: Record<string, unknown>;
    plans: unknown[];
  };
  const s = snapshot.state;
  require(
    count(s.revision, 1) &&
      state(s.state) &&
      typeof s.objective === "string" &&
      time(s.created_at) &&
      Array.isArray(s.origins) &&
      s.origins.every(
        (origin) =>
          object(origin) &&
          (origin.kind === "explicit" || origin.kind === "policy"),
      ) &&
      count(s.plan_count) &&
      optional(s.authorized_plan, (v): v is number => count(v, 1)) &&
      count(s.approval_renewals) &&
      optional(s.blocked_from, state) &&
      typeof s.unknown_effect === "boolean" &&
      count(s.recoveries) &&
      ["pending", "complete", "incomplete"].includes(String(s.evidence)) &&
      object(s.cleanup) &&
      ["none", "pending", "released", "unresolved"].includes(
        String(s.cleanup.status),
      ) &&
      optional(s.cleanup.retry_by, time),
  );
  parseReason(s.reason);
  if (s.approval !== null)
    require(
      object(s.approval) &&
        text(s.approval.approver_id) &&
        count(s.approval.plan_revision, 1) &&
        strings(s.approval.permitted_actions) &&
        time(s.approval.expires_at),
    );
  snapshot.plans.forEach(parsePlan);
  return value as unknown as Snapshot;
}
function parseAssignment(value: unknown, mission?: string): AssignmentDto {
  require(
    object(value) &&
      isUuid(value.assignment_id) &&
      isUuid(value.mission_id) &&
      (mission === undefined || value.mission_id === mission) &&
      count(value.plan_revision, 1) &&
      text(value.task_id) &&
      text(value.status) &&
      text(value.delivery) &&
      count(value.generation) &&
      count(value.attempts) &&
      optional(value.worker_id, text) &&
      optional(value.lease_expires_at, time) &&
      typeof value.stop_requested === "boolean",
  );
  return value as unknown as AssignmentDto;
}
function parseAccount(value: unknown): Account | null {
  if (value === null) return null;
  require(
    object(value) &&
      resources(value.capacity) &&
      resources(value.cleanup_reserve) &&
      resources(value.reserved) &&
      resources(value.consumed) &&
      resources(value.overrun),
  );
  return value as unknown as Account;
}
export function parseView(
  value: unknown,
  organization: string,
  product: string,
  mission: string,
): MissionView {
  require(
    object(value) &&
      value.schema_version === 1 &&
      Array.isArray(value.tasks) &&
      Array.isArray(value.assignments) &&
      Array.isArray(value.holds) &&
      object(value.recovery) &&
      typeof value.recovery.unknown_effect === "boolean" &&
      Array.isArray(value.recovery.rounds),
  );
  const view = value as Record<string, unknown> & {
    tasks: unknown[];
    assignments: unknown[];
    holds: unknown[];
    recovery: { rounds: unknown[] };
  };
  parseSnapshot(view.mission, organization, product, mission);
  if (view.admission !== null)
    require(
      object(view.admission) &&
        text(view.admission.work_fingerprint) &&
        optional(view.admission.policy_id, text) &&
        time(view.admission.admitted_at),
    );
  for (const task of view.tasks)
    require(
      object(task) &&
        text(task.task_id) &&
        count(task.max_attempts, 1) &&
        strings(task.actions) &&
        strings(task.after) &&
        optional(task.assignment_id, isUuid) &&
        optional(task.status, text) &&
        optional(task.delivery, text) &&
        optional(task.generation, (v): v is number => count(v)) &&
        optional(task.attempts, (v): v is number => count(v)),
    );
  const ids = new Set(view.tasks.map((task) => (task as TaskView).task_id));
  for (const task of view.tasks as TaskView[])
    require(task.after.every((id) => ids.has(id)));
  view.assignments.forEach((item) => parseAssignment(item, mission));
  for (const hold of view.holds)
    require(
      object(hold) &&
        text(hold.reservation_id) &&
        text(hold.purpose) &&
        resources(hold.held) &&
        resources(hold.used) &&
        time(hold.expires_at) &&
        text(hold.status),
    );
  parseAccount(view.budget);
  for (const round of view.recovery.rounds)
    require(
      object(round) &&
        text(round.round_id) &&
        isUuid(round.assignment_id) &&
        count(round.generation) &&
        text(round.reconciler) &&
        time(round.started_at) &&
        optional(round.finished_at, time) &&
        optional(round.result, text) &&
        optional(round.fenced_through, (v): v is number => count(v)) &&
        optional(round.proof, text) &&
        optional(round.decision, text),
    );
  return value as unknown as MissionView;
}
function parseSummary(value: unknown): Summary {
  require(
    object(value) &&
      isUuid(value.mission_id) &&
      count(value.revision, 1) &&
      state(value.state) &&
      typeof value.objective === "string" &&
      time(value.created_at) &&
      strings(value.origins) &&
      typeof value.unknown_effect === "boolean" &&
      text(value.evidence) &&
      optional(value.plan_revision, (v): v is number => count(v, 1)),
  );
  parseReason(value.reason);
  return value as unknown as Summary;
}
function parseCursorPage<T>(
  value: unknown,
  parse: (item: unknown) => T,
): CursorPage<T> {
  require(
    object(value) &&
      Array.isArray(value.items) &&
      (value.next_cursor === null || text(value.next_cursor)),
  );
  const page = value as { items: unknown[]; next_cursor: string | null };
  return { items: page.items.map(parse), next_cursor: page.next_cursor };
}
function parseEvent(
  value: unknown,
  organization: string,
  product: string,
  mission: string,
): HistoryEvent {
  require(
    object(value) &&
      value.schema_version === 1 &&
      isUuid(value.event_id) &&
      value.organization_id === organization &&
      value.product_id === product &&
      value.mission_id === mission &&
      count(value.revision, 1) &&
      text(value.command) &&
      optional(value.from_state, state) &&
      state(value.to_state) &&
      text(value.actor_kind) &&
      text(value.actor_id) &&
      time(value.occurred_at),
  );
  parseReason((value as Record<string, unknown>).reason);
  return value as unknown as HistoryEvent;
}
export function parsePolicy(value: unknown, policy?: string): PolicyDto {
  require(
    object(value) &&
      value.schema_version === 1 &&
      text(value.policy_id) &&
      (policy === undefined || value.policy_id === policy) &&
      text(value.owner_id) &&
      count(value.revision, 1) &&
      count(value.version, 1) &&
      ["disabled", "enabled", "suspended", "revoked"].includes(
        String(value.status),
      ) &&
      object(value.terms) &&
      optional(value.next_evaluation_at, time) &&
      optional(value.last_admitted_at, time),
  );
  return value as unknown as PolicyDto;
}
function parseStatus(value: unknown): ProductStatus {
  require(
    object(value) &&
      value.schema_version === 1 &&
      object(value.budget) &&
      Array.isArray(value.workers) &&
      Array.isArray(value.environments) &&
      strings(value.unavailable),
  );
  const status = value as Record<string, unknown> & {
    budget: Record<string, unknown>;
    workers: unknown[];
    environments: unknown[];
  };
  Object.values(status.budget).forEach(parseAccount);
  for (const worker of status.workers)
    require(
      object(worker) &&
        text(worker.worker_id) &&
        strings(worker.capabilities) &&
        typeof worker.enabled === "boolean" &&
        optional(worker.liveness, text),
    );
  for (const environment of status.environments)
    require(
      object(environment) &&
        isUuid(environment.environment_id) &&
        typeof environment.target_revision === "string" &&
        typeof environment.fingerprint === "string" &&
        typeof environment.ready === "boolean" &&
        time(environment.valid_until),
    );
  return value as unknown as ProductStatus;
}
function parsePreview(value: unknown): Preview {
  require(
    object(value) &&
      value.schema_version === 1 &&
      text(value.outcome) &&
      optional(value.reason, text) &&
      typeof value.work_fingerprint === "string" &&
      optional(value.coalesce_with, isUuid) &&
      resources(value.estimate) &&
      strings(value.blocked),
  );
  return value as unknown as Preview;
}

const statusOf: Record<ErrorCode, number> = {
  unauthenticated: 401,
  forbidden: 403,
  not_found: 404,
  invalid_input: 422,
  stale_revision: 409,
  request_conflict: 409,
  rejected: 409,
  unavailable: 503,
  invalid_response: 0,
};
export function parseError(value: unknown, status: number): MissionError {
  const fallback: Record<number, ErrorCode> = {
    401: "unauthenticated",
    403: "forbidden",
    404: "not_found",
    502: "unavailable",
    503: "unavailable",
    504: "unavailable",
  };
  if (!object(value) || !object(value.error))
    return new MissionError(fallback[status] ?? "invalid_response");
  const { code, details } = value.error;
  if (
    typeof code !== "string" ||
    !(code in statusOf) ||
    code === "invalid_response" ||
    statusOf[code as ErrorCode] !== status
  )
    return new MissionError(fallback[status] ?? "invalid_response");
  const safe = object(details) ? details : {};
  const fields: Field[] = [];
  if (code === "invalid_input" && Array.isArray(safe.fields)) {
    for (const field of safe.fields) {
      if (
        !object(field) ||
        typeof field.path !== "string" ||
        !field.path.startsWith("/") ||
        ![
          "required",
          "invalid_format",
          "out_of_range",
          "unknown_field",
        ].includes(String(field.reason))
      )
        return new MissionError("invalid_response");
      fields.push({
        path: field.path,
        reason: field.reason as Field["reason"],
      });
    }
  }
  // Only stable vocabulary is shown; server detail text is not copied into the UI.
  const reason =
    typeof safe.reason === "string" && /^[a-z0-9_:,-]{1,80}$/.test(safe.reason)
      ? safe.reason
      : "";
  return new MissionError(
    code as ErrorCode,
    reason,
    fields,
    safe.retryable === true,
  );
}

export interface Scope {
  organization: string;
  product: string;
}
export interface MissionCommand {
  request_key: string;
  expected_revision: number;
  detail?: string;
}
export interface ApproveCommand extends MissionCommand {
  plan_revision: number;
  permitted_actions: string[];
  expires_at: string;
}
export interface AdmitCommand {
  request_key: string;
  fresh: boolean;
  work: Record<string, unknown>;
}
export interface PolicyStatusCommand {
  request_key: string;
  expected_version: number;
  status: PolicyControl;
}
export type Verb = "pause" | "resume" | "cancel" | "approve" | "deny";

export function newRequestKey(prefix: string): string {
  return `${prefix}-${crypto.randomUUID()}`;
}

export class MissionClient {
  constructor(
    private fetcher: typeof fetch = (...args) => fetch(...args),
    private token = "",
  ) {}
  private base({ organization, product }: Scope): string {
    if (!isUuid(organization) || !isUuid(product))
      throw new MissionError("not_found");
    return `/organizations/${organization}/products/${product}`;
  }
  private async request(
    path: string,
    signal: AbortSignal | undefined,
    method = "GET",
    body?: object,
    created = false,
  ): Promise<unknown> {
    let response: Response;
    try {
      response = await this.fetcher(`/api/v1${path}`, {
        method,
        signal,
        credentials: "same-origin",
        headers: {
          Accept: "application/json",
          ...(body ? { "Content-Type": "application/json" } : {}),
          ...(this.token ? { Authorization: `Bearer ${this.token}` } : {}),
        },
        ...(body ? { body: JSON.stringify(body) } : {}),
      });
    } catch (error) {
      if (signal?.aborted) throw error;
      throw new MissionError("unavailable");
    }
    let value: unknown;
    try {
      value = await response.json();
    } catch {
      if (signal?.aborted) throw new DOMException("Aborted", "AbortError");
      if (!response.ok) throw parseError(null, response.status);
      return invalid();
    }
    if (!response.ok) throw parseError(value, response.status);
    if (response.status !== (created ? 201 : 200)) return invalid();
    return value;
  }
  private mission(scope: Scope, mission: string) {
    if (!isUuid(mission)) throw new MissionError("not_found");
    return `${this.base(scope)}/missions/${mission}`;
  }
  async preview(
    scope: Scope,
    command: AdmitCommand,
    signal?: AbortSignal,
  ): Promise<Preview> {
    return parsePreview(
      await this.request(
        `${this.base(scope)}/mission-previews`,
        signal,
        "POST",
        command,
      ),
    );
  }
  async create(
    scope: Scope,
    command: AdmitCommand,
    signal?: AbortSignal,
  ): Promise<Admission> {
    const value = await this.request(
      `${this.base(scope)}/missions`,
      signal,
      "POST",
      command,
      true,
    );
    require(
      object(value) &&
        value.schema_version === 1 &&
        text(value.outcome) &&
        optional(value.reason, text) &&
        optional(value.event_id, isUuid),
    );
    const result = value as Record<string, unknown>;
    if (result.mission !== null)
      parseSnapshot(result.mission, scope.organization, scope.product);
    return value as unknown as Admission;
  }
  async list(
    scope: Scope,
    states: MissionState[],
    cursor?: string,
    signal?: AbortSignal,
  ): Promise<CursorPage<Summary>> {
    const query = new URLSearchParams({ limit: "50" });
    for (const item of states) query.append("state", item);
    if (cursor) query.set("cursor", cursor);
    return parseCursorPage(
      await this.request(`${this.base(scope)}/missions?${query}`, signal),
      parseSummary,
    );
  }
  async queue(
    scope: Scope,
    cursor?: string,
    signal?: AbortSignal,
  ): Promise<CursorPage<QueueItem>> {
    const query = new URLSearchParams({ limit: "50" });
    if (cursor) query.set("cursor", cursor);
    return parseCursorPage(
      await this.request(`${this.base(scope)}/mission-queue?${query}`, signal),
      (item) => {
        require(object(item) && state(item.mission_state));
        parseAssignment((item as Record<string, unknown>).assignment);
        return item as unknown as QueueItem;
      },
    );
  }
  async get(
    scope: Scope,
    mission: string,
    signal?: AbortSignal,
  ): Promise<MissionView> {
    return parseView(
      await this.request(this.mission(scope, mission), signal),
      scope.organization,
      scope.product,
      mission,
    );
  }
  async history(
    scope: Scope,
    mission: string,
    after = 0,
    signal?: AbortSignal,
  ): Promise<{ items: HistoryEvent[]; next: number | null }> {
    const value = await this.request(
      `${this.mission(scope, mission)}/history?after_revision=${after}&limit=50`,
      signal,
    );
    require(
      object(value) &&
        Array.isArray(value.items) &&
        optional(value.next_after_revision, (v): v is number => count(v, 1)),
    );
    const page = value as {
      items: unknown[];
      next_after_revision: number | null;
    };
    const items = page.items.map((item) =>
      parseEvent(item, scope.organization, scope.product, mission),
    );
    for (let i = 1; i < items.length; i++)
      require(items[i].revision > items[i - 1].revision);
    require(items.every((item) => item.revision > after));
    return { items, next: page.next_after_revision };
  }
  async activity(
    scope: Scope,
    mission: string,
    after = 0,
    signal?: AbortSignal,
  ): Promise<{ items: ActivityEntry[]; next: number | null }> {
    const value = await this.request(
      `${this.mission(scope, mission)}/activity?after=${after}&limit=50`,
      signal,
    );
    require(
      object(value) &&
        Array.isArray(value.items) &&
        optional(value.next_after, (v): v is number => count(v, 1)),
    );
    const page = value as { items: unknown[]; next_after: number | null };
    for (const item of page.items)
      require(
        object(item) &&
          count(item.position, 1) &&
          (item.position as number) > after &&
          text(item.event_type) &&
          time(item.recorded_at),
      );
    return { items: page.items as ActivityEntry[], next: page.next_after };
  }
  async command(
    scope: Scope,
    mission: string,
    verb: Verb,
    command: MissionCommand | ApproveCommand,
    signal?: AbortSignal,
  ): Promise<CommandResult> {
    return this.result(
      scope,
      mission,
      await this.request(
        `${this.mission(scope, mission)}/${verb}`,
        signal,
        "POST",
        command,
      ),
    );
  }
  /** Only the scope, key and revision are sent: the server settles from target evidence. */
  async reconcile(
    scope: Scope,
    mission: string,
    command: { request_key: string; expected_revision: number },
    signal?: AbortSignal,
  ): Promise<CommandResult> {
    const body = {
      request_key: command.request_key,
      expected_revision: command.expected_revision,
    };
    return this.result(
      scope,
      mission,
      await this.request(
        `${this.mission(scope, mission)}/reconcile`,
        signal,
        "POST",
        body,
      ),
    );
  }
  private result(scope: Scope, mission: string, value: unknown): CommandResult {
    require(
      object(value) &&
        value.schema_version === 1 &&
        optional(value.event_id, isUuid),
    );
    parseSnapshot(
      (value as Record<string, unknown>).mission,
      scope.organization,
      scope.product,
      mission,
    );
    return value as unknown as CommandResult;
  }
  async policies(scope: Scope, signal?: AbortSignal): Promise<PolicyDto[]> {
    const value = await this.request(`${this.base(scope)}/policies`, signal);
    require(object(value) && Array.isArray(value.items));
    return ((value as { items: unknown[] }).items as unknown[]).map((item) =>
      parsePolicy(item),
    );
  }
  async policy(
    scope: Scope,
    policy: string,
    signal?: AbortSignal,
  ): Promise<PolicyDto> {
    return parsePolicy(
      await this.request(
        `${this.base(scope)}/policies/${encodeURIComponent(policy)}`,
        signal,
      ),
      policy,
    );
  }
  async setPolicyStatus(
    scope: Scope,
    policy: string,
    command: PolicyStatusCommand,
    signal?: AbortSignal,
  ): Promise<PolicyDto> {
    return parsePolicy(
      await this.request(
        `${this.base(scope)}/policies/${encodeURIComponent(policy)}/status`,
        signal,
        "POST",
        command,
      ),
      policy,
    );
  }
  async status(scope: Scope, signal?: AbortSignal): Promise<ProductStatus> {
    return parseStatus(
      await this.request(`${this.base(scope)}/operations`, signal),
    );
  }
}
