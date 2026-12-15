/* eslint-disable svelte/prefer-svelte-reactivity -- Intent and dedup maps are request bookkeeping, never rendered. */
import { MissionClient, MissionError, newRequestKey } from "./client";
import type {
  ActivityEntry,
  AdmitCommand,
  Admission,
  ApproveCommand,
  CursorPage,
  HistoryEvent,
  MissionCommand,
  MissionState,
  MissionView,
  PolicyControl,
  PolicyDto,
  Preview,
  ProductStatus,
  QueueItem,
  Scope,
  Summary,
  Verb,
} from "./client";

export type Status = "idle" | "loading" | "ready" | "error";
export type Outcome =
  | { status: "done" }
  | { status: "error"; error: MissionError }
  | { status: "discarded" };
type Ticket = {
  generation: number;
  organization: string;
  product: string;
  mission: string;
  missionGeneration: number;
  signal: AbortSignal;
};
type Section =
  "missions" | "queue" | "status" | "policies" | "view" | "timeline";
const emptyPage = <T>(): CursorPage<T> => ({ items: [], next_cursor: null });
const safe = (error: unknown) =>
  error instanceof MissionError ? error : new MissionError("unavailable");
const aborted = (error: unknown) =>
  error instanceof DOMException && error.name === "AbortError";
const definitive = (error: MissionError) => !error.ambiguous;

/** Stable fingerprint of a command's input, independent of key order. */
export function fingerprint(value: unknown): string {
  return JSON.stringify(value, (_key, item) =>
    item && typeof item === "object" && !Array.isArray(item)
      ? Object.fromEntries(
          Object.entries(item as Record<string, unknown>).sort(([a], [b]) =>
            a < b ? -1 : a > b ? 1 : 0,
          ),
        )
      : item,
  );
}

/**
 * Mission view state for one principal (client). Every scope or principal change
 * aborts requests and advances a generation; every callback checks its captured
 * generation, organization, product and mission before writing state, so an
 * A→B→A selection rejects the first A response even though the identifiers match.
 *
 * Product reads and every write live as long as the product scope; mission reads
 * also end when another mission is selected. Busy flags are owned by a token, so
 * a late completion never clears a newer operation's flag, and every operation
 * releases the flag it set even when its result is discarded.
 */
export class MissionStore {
  organizationId = $state("");
  productId = $state("");
  canWrite = $state(false);
  missions = $state<CursorPage<Summary>>(emptyPage());
  stateFilter = $state<MissionState[]>([]);
  queue = $state<CursorPage<QueueItem>>(emptyPage());
  productStatus = $state<ProductStatus | null>(null);
  policies = $state<PolicyDto[]>([]);
  missionId = $state("");
  view = $state<MissionView | null>(null);
  viewReadAt = $state("");
  stale = $state(false);
  history = $state<HistoryEvent[]>([]);
  historyNext = $state<number | null>(null);
  activity = $state<ActivityEntry[]>([]);
  activityNext = $state<number | null>(null);
  preview = $state<Preview | null>(null);
  admission = $state<Admission | null>(null);
  status = $state<Record<Section, Status>>({
    missions: "idle",
    queue: "idle",
    status: "idle",
    policies: "idle",
    view: "idle",
    timeline: "idle",
  });
  errors = $state<Partial<Record<Section, MissionError>>>({});
  pending = $state("");
  morePending = $state(false);
  announcement = $state("");
  /** Increments when visible scope changes so components can drop local input. */
  scopeEpoch = $state(0);
  private generation = 0;
  private missionGeneration = 0;
  private pendingToken = 0;
  private moreToken = 0;
  private abort = new AbortController();
  private missionAbort = new AbortController();
  /** Last ambiguous attempt per action: same input reuses the same request key. */
  private intents = new Map<string, { fingerprint: string; key: string }>();
  /** Highest policy control version seen; older bodies never replace newer ones. */
  private policyVersions = new Map<string, number>();

  /**
   * `onLost` lets the owner of the scope (the registry) refresh after a loss.
   * `onMissionGone` follows a missing mission once the product's mission list
   * was read again, so the view can settle focus on that list.
   */
  constructor(
    private client: MissionClient,
    private onLost: () => void = () => {},
    private onMissionGone: () => void = () => {},
  ) {}

  get scope(): Scope {
    return { organization: this.organizationId, product: this.productId };
  }
  /** Product lifetime: product reads and all writes; selecting a mission does not end it. */
  private ticket(mission = false): Ticket {
    return {
      generation: this.generation,
      organization: this.organizationId,
      product: this.productId,
      mission: this.missionId,
      missionGeneration: this.missionGeneration,
      signal: mission
        ? AbortSignal.any([this.abort.signal, this.missionAbort.signal])
        : this.abort.signal,
    };
  }
  private busy(kind: "pending" | "more", action: string | true): () => void {
    if (kind === "pending") {
      const token = ++this.pendingToken;
      this.pending = action as string;
      return () => {
        if (token === this.pendingToken) this.pending = "";
      };
    }
    const token = ++this.moreToken;
    this.morePending = true;
    return () => {
      if (token === this.moreToken) this.morePending = false;
    };
  }
  private current(ticket: Ticket, mission = false) {
    return (
      !ticket.signal.aborted &&
      ticket.generation === this.generation &&
      ticket.organization === this.organizationId &&
      ticket.product === this.productId &&
      (!mission ||
        (ticket.mission === this.missionId &&
          ticket.missionGeneration === this.missionGeneration))
    );
  }
  private set(section: Section, value: Status, error?: MissionError) {
    this.status = { ...this.status, [section]: value };
    const errors = { ...this.errors };
    if (error) errors[section] = error;
    else delete errors[section];
    this.errors = errors;
  }
  private clearMission() {
    this.missionAbort.abort();
    this.missionAbort = new AbortController();
    this.missionGeneration++;
    this.missionId = "";
    this.view = null;
    this.viewReadAt = "";
    this.stale = false;
    this.history = [];
    this.historyNext = null;
    this.activity = [];
    this.activityNext = null;
    this.status = { ...this.status, view: "idle", timeline: "idle" };
    const errors = { ...this.errors };
    delete errors.view;
    delete errors.timeline;
    this.errors = errors;
  }
  private clearScope() {
    this.abort.abort();
    this.abort = new AbortController();
    this.generation++;
    this.scopeEpoch++;
    this.clearMission();
    this.missions = emptyPage();
    this.queue = emptyPage();
    this.productStatus = null;
    this.policies = [];
    this.preview = null;
    this.admission = null;
    this.pendingToken++;
    this.moreToken++;
    this.pending = "";
    this.morePending = false;
    this.intents.clear();
    this.policyVersions.clear();
    this.status = {
      missions: "idle",
      queue: "idle",
      status: "idle",
      policies: "idle",
      view: "idle",
      timeline: "idle",
    };
    this.errors = {};
  }
  dispose() {
    this.clearScope();
    this.organizationId = "";
    this.productId = "";
    this.canWrite = false;
    this.announcement = "";
  }
  /** Scope comes from the registry selection; any change erases all mission state. */
  async setScope(organization: string, product: string, canWrite: boolean) {
    this.canWrite = canWrite;
    if (organization === this.organizationId && product === this.productId)
      return;
    this.clearScope();
    this.organizationId = organization;
    this.productId = product;
    this.announcement = "";
    if (organization && product) await this.refreshProduct();
  }
  async refreshProduct() {
    if (!this.organizationId || !this.productId) return;
    await Promise.all([
      this.loadMissions(),
      this.loadQueue(),
      this.loadStatus(),
      this.loadPolicies(),
    ]);
  }
  private async read<T>(
    section: Section,
    load: (ticket: Ticket) => Promise<T>,
    apply: (value: T) => void,
    mission = false,
  ) {
    const ticket = this.ticket(mission);
    this.set(section, "loading");
    try {
      const value = await load(ticket);
      if (!this.current(ticket, mission)) return;
      apply(value);
      this.set(section, "ready");
    } catch (error) {
      if (aborted(error) || !this.current(ticket, mission)) return;
      await this.fail(section, safe(error));
    }
  }
  /** A product-level not found means the product is no longer visible to this principal. */
  private lost(section: Section, error: MissionError) {
    return (
      error.code === "unauthenticated" ||
      error.code === "forbidden" ||
      (error.code === "not_found" &&
        section !== "view" &&
        section !== "timeline")
    );
  }
  private async fail(section: Section, error: MissionError) {
    if (this.lost(section, error)) this.deny(error, section);
    else if (error.code === "not_found") await this.missionGone(error, section);
    else this.set(section, "error", error);
  }
  /**
   * A mission-level not found is either a missing mission or a product the
   * principal can no longer read (a revoked grant hides both alike). Erase the
   * mission at once so nothing stale stays visible, then read the product: if
   * that is also refused, scope was lost and everything is erased via `deny`,
   * which also asks the registry to refresh the session.
   */
  private async missionGone(error: MissionError, section: Section) {
    this.clearMission();
    this.set(section, "error", error);
    this.announcement = "The selected mission is not available.";
    const ticket = this.ticket();
    const filter = [...this.stateFilter];
    try {
      const page = await this.client.list(
        ticket,
        filter,
        undefined,
        ticket.signal,
      );
      if (!this.current(ticket)) return;
      this.missions = page;
      this.onMissionGone();
    } catch (probe) {
      if (aborted(probe) || !this.current(ticket)) return;
      const failure = safe(probe);
      if (this.lost("missions", failure)) this.deny(failure, "missions");
      else this.set("missions", "error", failure);
    }
  }
  /**
   * Lost access erases every scoped value, including previews, admissions and
   * pending intents, and invalidates in-flight reads and writes. Nothing is replayed.
   */
  private deny(error: MissionError, section: Section) {
    this.clearScope();
    this.set(section, "error", error);
    this.announcement = error.message;
    this.onLost();
  }
  async setFilter(states: MissionState[]) {
    this.stateFilter = states;
    await this.loadMissions();
  }
  loadMissions() {
    const filter = [...this.stateFilter];
    return this.read(
      "missions",
      (t) => this.client.list(t, filter, undefined, t.signal),
      (page) => (this.missions = page),
    );
  }
  loadQueue() {
    return this.read(
      "queue",
      (t) => this.client.queue(t, undefined, t.signal),
      (page) => (this.queue = page),
    );
  }
  loadStatus() {
    return this.read(
      "status",
      (t) => this.client.status(t, t.signal),
      (value) => (this.productStatus = value),
    );
  }
  loadPolicies() {
    return this.read(
      "policies",
      (t) => this.client.policies(t, t.signal),
      (items) => {
        this.policies = items.map((item) => this.newest(item));
      },
    );
  }
  /** Monotonic by control version: a delayed or replayed body cannot reverse a newer one. */
  private newest(policy: PolicyDto): PolicyDto {
    const known = this.policyVersions.get(policy.policy_id) ?? 0;
    const shown = this.policies.find((p) => p.policy_id === policy.policy_id);
    if (policy.version < known && shown) return shown;
    this.policyVersions.set(policy.policy_id, Math.max(known, policy.version));
    return policy;
  }
  private applyPolicy(policy: PolicyDto) {
    const next = this.newest(policy);
    this.policies = this.policies.some((p) => p.policy_id === next.policy_id)
      ? this.policies.map((p) => (p.policy_id === next.policy_id ? next : p))
      : [...this.policies, next];
  }
  async more(kind: "missions" | "queue") {
    if (this.morePending) return;
    const page = this[kind];
    const cursor = page.next_cursor;
    if (!cursor) return;
    const ticket = this.ticket();
    const filter = [...this.stateFilter];
    const release = this.busy("more", true);
    try {
      if (kind === "missions") {
        const next = await this.client.list(
          ticket,
          filter,
          cursor,
          ticket.signal,
        );
        if (!this.current(ticket)) return;
        if (next.next_cursor === cursor)
          throw new MissionError("invalid_response");
        const ids = new Set(this.missions.items.map((m) => m.mission_id));
        this.missions = {
          items: [
            ...this.missions.items,
            ...next.items.filter((m) => !ids.has(m.mission_id)),
          ],
          next_cursor: next.next_cursor,
        };
      } else {
        const next = await this.client.queue(ticket, cursor, ticket.signal);
        if (!this.current(ticket)) return;
        if (next.next_cursor === cursor)
          throw new MissionError("invalid_response");
        const ids = new Set(
          this.queue.items.map((q) => q.assignment.assignment_id),
        );
        this.queue = {
          items: [
            ...this.queue.items,
            ...next.items.filter((q) => !ids.has(q.assignment.assignment_id)),
          ],
          next_cursor: next.next_cursor,
        };
      }
    } catch (error) {
      if (!aborted(error) && this.current(ticket))
        await this.fail(kind, safe(error));
    } finally {
      release();
    }
  }

  // -- mission detail ---------------------------------------------------------------

  async selectMission(id: string) {
    this.clearMission();
    this.missionId = id;
    if (id) await this.refreshMission();
  }
  async refreshMission() {
    if (!this.missionId) return;
    const mission = this.missionId;
    await Promise.all([
      this.read(
        "view",
        (t) => this.client.get(t, mission, t.signal),
        (view) => this.applyView(view),
        true,
      ),
      this.loadTimeline(),
    ]);
  }
  /** Revisions only move forward; a late or replayed snapshot never replaces a newer one. */
  private applyView(view: MissionView) {
    const shown = this.view?.mission.state.revision ?? 0;
    if (view.mission.state.revision < shown) return;
    this.view = view;
    this.viewReadAt = new Date().toISOString();
    this.stale = false;
  }
  private loadTimeline() {
    const mission = this.missionId;
    return this.read(
      "timeline",
      async (t) =>
        Promise.all([
          this.client.history(t, mission, 0, t.signal),
          this.client.activity(t, mission, 0, t.signal),
        ]),
      ([history, activity]) => {
        this.history = history.items;
        this.historyNext = history.next;
        this.activity = activity.items;
        this.activityNext = activity.next;
      },
      true,
    );
  }
  async moreTimeline(kind: "history" | "activity") {
    if (this.morePending) return;
    const after = kind === "history" ? this.historyNext : this.activityNext;
    if (after === null) return;
    const ticket = this.ticket(true);
    const release = this.busy("more", true);
    try {
      if (kind === "history") {
        const page = await this.client.history(
          ticket,
          ticket.mission,
          after,
          ticket.signal,
        );
        if (!this.current(ticket, true)) return;
        const seen = new Set(this.history.map((e) => e.event_id));
        this.history = [
          ...this.history,
          ...page.items.filter((e) => !seen.has(e.event_id)),
        ];
        this.historyNext = page.next === after ? null : page.next;
      } else {
        const page = await this.client.activity(
          ticket,
          ticket.mission,
          after,
          ticket.signal,
        );
        if (!this.current(ticket, true)) return;
        const seen = new Set(this.activity.map((e) => e.position));
        this.activity = [
          ...this.activity,
          ...page.items.filter((e) => !seen.has(e.position)),
        ];
        this.activityNext = page.next === after ? null : page.next;
      }
    } catch (error) {
      if (!aborted(error) && this.current(ticket, true))
        await this.fail("timeline", safe(error));
    } finally {
      release();
    }
  }

  // -- mutations --------------------------------------------------------------------

  /**
   * Reuse the request key only for an identical retry after an ambiguous outcome.
   * Any change to the input gets a new key, so a changed write is a new request.
   */
  requestKey(action: string, input: unknown): string {
    const print = fingerprint(input);
    const prior = this.intents.get(action);
    if (prior && prior.fingerprint === print) return prior.key;
    const key = newRequestKey(action.split(":")[0]);
    this.intents.set(action, { fingerprint: print, key });
    return key;
  }
  /** Whether the next identical submission will replay an ambiguous earlier attempt. */
  retrying(action: string, input: unknown) {
    return this.intents.get(action)?.fingerprint === fingerprint(input);
  }
  private async mutate<T>(
    action: string,
    input: unknown,
    send: (key: string, ticket: Ticket) => Promise<T>,
    apply: (value: T, ticket: Ticket) => Promise<void> | void,
    mission = false,
  ): Promise<Outcome> {
    if (this.pending) return { status: "discarded" };
    if (!this.canWrite)
      return { status: "error", error: new MissionError("forbidden") };
    // Writes are not aborted by selecting another mission: the server may still
    // apply them, so their completion must be observed and their flag released.
    const ticket = this.ticket();
    const key = this.requestKey(action, input);
    const release = this.busy("pending", action);
    this.announcement = "";
    const discarded = { status: "discarded" } as const;
    try {
      const value = await send(key, ticket);
      if (!this.current(ticket, mission)) return discarded;
      this.intents.delete(action);
      await apply(value, ticket);
      return this.current(ticket, mission) ? { status: "done" } : discarded;
    } catch (error) {
      if (!this.current(ticket, mission)) return discarded;
      const failure = aborted(error)
        ? new MissionError("unavailable")
        : safe(error);
      // Definitive answers end the intent; the input itself stays in the form.
      if (definitive(failure)) this.intents.delete(action);
      if (failure.code === "unauthenticated") {
        this.deny(failure, mission ? "view" : "missions");
        return discarded;
      }
      // A write answered not found lost its mission or its product, like a read.
      if (failure.code === "not_found") {
        if (mission) await this.missionGone(failure, "view");
        else this.deny(failure, "missions");
        return discarded;
      }
      // Write authority was withdrawn (for example a demotion to reader): hide
      // controls at once and have the registry read a fresh session.
      if (failure.code === "forbidden") {
        this.canWrite = false;
        this.announcement = failure.message;
        this.onLost();
      }
      if (failure.code === "stale_revision") {
        await (mission ? this.refreshMission() : this.loadPolicies());
        if (!this.current(ticket, mission)) return discarded;
        this.stale = true;
      }
      return { status: "error", error: failure };
    } finally {
      release();
    }
  }
  async runPreview(
    work: Record<string, unknown>,
    fresh: boolean,
  ): Promise<Outcome> {
    const input = { work, fresh };
    return this.mutate(
      "preview",
      input,
      (key, t) =>
        this.client.preview(
          t,
          { request_key: key, ...input } as AdmitCommand,
          t.signal,
        ),
      (preview) => {
        this.preview = preview;
        this.announcement = `Preview: ${preview.outcome}${preview.blocked.length ? `, ${preview.blocked.length} blocked prerequisites` : ""}. Nothing was admitted.`;
      },
    );
  }
  async createMission(
    work: Record<string, unknown>,
    fresh: boolean,
  ): Promise<Outcome> {
    const input = { work, fresh };
    // A manual selection made while the creation is pending wins over it.
    const selection = this.missionGeneration;
    return this.mutate(
      "create",
      input,
      (key, t) =>
        this.client.create(
          t,
          { request_key: key, ...input } as AdmitCommand,
          t.signal,
        ),
      async (admission, ticket) => {
        this.admission = admission;
        this.preview = null;
        this.announcement = `Admission ${admission.outcome}.`;
        await this.refreshProduct();
        if (
          admission.mission &&
          this.current(ticket) &&
          this.missionGeneration === selection
        )
          await this.selectMission(admission.mission.mission_id);
      },
    );
  }
  async command(
    verb: Verb,
    input:
      Omit<MissionCommand, "request_key"> | Omit<ApproveCommand, "request_key">,
  ): Promise<Outcome> {
    const mission = this.missionId;
    return this.mutate(
      `${verb}:${mission}`,
      input,
      (key, t) =>
        this.client.command(
          t,
          mission,
          verb,
          { ...input, request_key: key } as MissionCommand,
          t.signal,
        ),
      (result, ticket) =>
        this.afterCommand(
          ticket,
          result.mission.state.revision,
          `${verb} recorded`,
        ),
      true,
    );
  }
  async reconcile(expected_revision: number): Promise<Outcome> {
    const mission = this.missionId;
    return this.mutate(
      `reconcile:${mission}`,
      { expected_revision },
      (key, t) =>
        this.client.reconcile(
          t,
          mission,
          { request_key: key, expected_revision },
          t.signal,
        ),
      (result, ticket) =>
        this.afterCommand(
          ticket,
          result.mission.state.revision,
          "Reconciliation recorded",
        ),
      true,
    );
  }
  /** Replays return the recorded body, so always read canonical state afterwards. */
  private async afterCommand(
    ticket: Ticket,
    revision: number,
    message: string,
  ) {
    this.announcement = `${message}. Mission revision ${revision}. Reading current state.`;
    await Promise.all([
      this.refreshMission(),
      this.loadMissions(),
      this.loadQueue(),
    ]);
    if (!this.current(ticket, true)) return;
    if (this.view)
      this.announcement = `${message}. Mission is ${this.view.mission.state.state.replaceAll("_", " ")} at revision ${this.view.mission.state.revision}.`;
  }
  async setPolicyStatus(
    policy: PolicyDto,
    status: PolicyControl,
  ): Promise<Outcome> {
    const input = { expected_version: policy.version, status };
    return this.mutate(
      `policy:${policy.policy_id}`,
      input,
      (key, t) =>
        this.client.setPolicyStatus(
          t,
          policy.policy_id,
          { request_key: key, ...input },
          t.signal,
        ),
      async (result, ticket) => {
        this.applyPolicy(result);
        const canonical = await this.client.policy(
          ticket,
          policy.policy_id,
          ticket.signal,
        );
        if (!this.current(ticket)) return;
        this.applyPolicy(canonical);
        const shown = this.policies.find(
          (p) => p.policy_id === policy.policy_id,
        );
        const state = `Policy ${policy.policy_id} is ${shown?.status} at control version ${shown?.version}.`;
        if (shown?.status === "revoked") {
          // Revocation cancels missions that no remaining origin authorizes.
          this.announcement = `${state} Revocation is final and cancels missions no remaining origin authorizes. Reading missions.`;
          await Promise.all([
            this.loadMissions(),
            this.loadQueue(),
            this.refreshMission(),
          ]);
          if (!this.current(ticket)) return;
          this.announcement = `${state} Revocation is final and cancels missions no remaining origin authorizes; the mission list shows their current state.`;
        } else
          this.announcement = `${state} Existing missions keep their state.`;
      },
    );
  }
  async refreshPolicy(id: string) {
    const ticket = this.ticket();
    try {
      const policy = await this.client.policy(ticket, id, ticket.signal);
      if (this.current(ticket)) this.applyPolicy(policy);
    } catch (error) {
      if (!aborted(error) && this.current(ticket))
        await this.fail("policies", safe(error));
    }
  }
}
