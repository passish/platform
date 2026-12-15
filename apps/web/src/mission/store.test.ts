import { afterEach, expect, it, vi } from "vitest";
import { MissionClient, MissionError } from "./client";
import type { CommandResult, MissionView, PolicyDto } from "./client";
import { MissionStore } from "./store.svelte";
import { BOOKING, ENV, ORG, SHOP, missionFixture } from "./testing/fixture";

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (error: unknown) => void;
  const promise = new Promise<T>((yes, no) => {
    resolve = yes;
    reject = no;
  });
  return { promise, resolve, reject };
}
function setup(options = {}) {
  const fixture = missionFixture(options);
  const client = new MissionClient(fixture.fetcher);
  return { fixture, client, store: new MissionStore(client) };
}
/** Simulate a server or proxy that ignores abort: only generations protect state. */
function ignoreAbort() {
  return vi
    .spyOn(AbortController.prototype, "abort")
    .mockImplementation(() => {});
}
afterEach(() => vi.restoreAllMocks());

it("discards a delayed mission read after A-B-A selection even if abort is ignored", async () => {
  const abort = ignoreAbort();
  const { fixture, client, store } = setup();
  const a = fixture.add(SHOP, "A", "running", { seed: "completed" });
  const b = fixture.add(SHOP, "B", "running");
  await store.setScope(ORG, SHOP, true);
  const old = deferred<MissionView>();
  const real = client.get.bind(client);
  const get = vi
    .spyOn(client, "get")
    .mockImplementationOnce(() => old.promise)
    .mockImplementation(real);
  const first = store.selectMission(a.id);
  await store.selectMission(b.id);
  fixture.bump(a);
  await store.selectMission(a.id);
  expect(store.view?.mission.state.revision).toBe(4);
  old.resolve(
    fixture.view({
      ...a,
      state: { ...a.state, revision: 3, objective: "Old A" },
    }) as unknown as MissionView,
  );
  await first;
  expect(store.view?.mission.state.objective).toBe("A");
  expect(store.view?.mission.state.revision).toBe(4);
  expect(get).toHaveBeenCalledTimes(3);
  abort.mockRestore();
});

it("erases scoped state on product change and rejects a late A-B-A list page", async () => {
  ignoreAbort();
  const { fixture, client, store } = setup();
  fixture.add(SHOP, "Shop work", "running");
  fixture.add(BOOKING, "Booking work", "queued");
  await store.setScope(ORG, SHOP, true);
  await store.selectMission(store.missions.items[0].mission_id);
  const old = deferred<Awaited<ReturnType<MissionClient["list"]>>>();
  const real = client.list.bind(client);
  vi.spyOn(client, "list")
    .mockImplementationOnce(() => old.promise)
    .mockImplementation(real);
  const late = store.loadMissions();
  await store.setScope(ORG, BOOKING, true);
  expect(store.missionId).toBe("");
  expect(store.view).toBeNull();
  expect(store.missions.items.map((m) => m.objective)).toEqual([
    "Booking work",
  ]);
  await store.setScope(ORG, SHOP, true);
  old.resolve({ items: [], next_cursor: null });
  await late;
  expect(store.missions.items.map((m) => m.objective)).toEqual(["Shop work"]);
});

it("discards a late mutation callback after the scope changed and back", async () => {
  ignoreAbort();
  const { fixture, client, store } = setup();
  const mission = fixture.add(SHOP, "Shop", "running");
  await store.setScope(ORG, SHOP, true);
  await store.selectMission(mission.id);
  const held = deferred<CommandResult>();
  vi.spyOn(client, "command").mockImplementationOnce(() => held.promise);
  const pause = store.command("pause", { expected_revision: 3 });
  await store.setScope(ORG, BOOKING, true);
  await store.setScope(ORG, SHOP, true);
  held.resolve({
    mission: fixture.snapshot({
      ...mission,
      state: { ...mission.state, state: "paused", revision: 9 },
    }) as never,
    event_id: null,
  });
  expect(await pause).toEqual({ status: "discarded" });
  expect(store.view).toBeNull();
  expect(store.announcement).toBe("");
});

it("reuses the request key only for an identical retry after an ambiguous failure", async () => {
  const { fixture, client, store } = setup();
  const mission = fixture.add(SHOP, "Shop", "running");
  await store.setScope(ORG, SHOP, true);
  await store.selectMission(mission.id);
  const keys: string[] = [];
  const real = client.command.bind(client);
  vi.spyOn(client, "command").mockImplementation(async (...args) => {
    keys.push(args[3].request_key);
    if (keys.length === 1) {
      await real(...args); // Applied, but the response is lost.
      throw new MissionError("unavailable");
    }
    return real(...args);
  });
  const lost = await store.command("cancel", {
    expected_revision: 3,
    detail: "stop",
  });
  expect(lost.status === "error" && lost.error.ambiguous).toBe(true);
  expect(
    store.retrying(`cancel:${mission.id}`, {
      expected_revision: 3,
      detail: "stop",
    }),
  ).toBe(true);
  expect(
    await store.command("cancel", { expected_revision: 3, detail: "stop" }),
  ).toEqual({ status: "done" });
  expect(keys[1]).toBe(keys[0]);
  // Replay returned the recorded body; the store then read canonical state.
  expect(store.view?.mission.state.state).toBe("cancelled");
  expect(store.view?.mission.state.revision).toBe(4);
  expect(fixture.missions[0].history).toHaveLength(4);

  const key = store.requestKey("probe", { expected_revision: 3 });
  expect(store.requestKey("probe", { expected_revision: 3 })).toBe(key);
  expect(store.requestKey("probe", { expected_revision: 4 })).not.toBe(key);
});

it("keeps input and requires explicit action after a stale revision", async () => {
  const { fixture, client, store } = setup();
  const mission = fixture.add(SHOP, "Shop", "running");
  await store.setScope(ORG, SHOP, true);
  await store.selectMission(mission.id);
  fixture.bump(mission);
  const command = vi.spyOn(client, "command");
  const result = await store.command("pause", { expected_revision: 3 });
  expect(result.status === "error" && result.error.code).toBe("stale_revision");
  expect(command).toHaveBeenCalledTimes(1);
  expect(store.view?.mission.state.revision).toBe(4);
  expect(store.view?.mission.state.state).toBe("running");
  expect(await store.command("pause", { expected_revision: 4 })).toEqual({
    status: "done",
  });
  expect(store.view?.mission.state.state).toBe("paused");
});

it("ends the intent on a request conflict so the next submission is a new request", async () => {
  const { fixture, client, store } = setup();
  const mission = fixture.add(SHOP, "Shop", "running");
  await store.setScope(ORG, SHOP, true);
  await store.selectMission(mission.id);
  vi.spyOn(client, "command").mockRejectedValueOnce(
    new MissionError("request_conflict", "request_conflict"),
  );
  await store.command("pause", { expected_revision: 3 });
  expect(store.retrying(`pause:${mission.id}`, { expected_revision: 3 })).toBe(
    false,
  );
});

it("never lets a late replayed enable reverse a later suspension", async () => {
  const { fixture, client, store } = setup();
  fixture.addPolicy(SHOP, "release-check", "suspended");
  await store.setScope(ORG, SHOP, true);
  const policy = () =>
    store.policies.find((p) => p.policy_id === "release-check")!;
  expect(await store.setPolicyStatus(policy(), "enabled")).toEqual({
    status: "done",
  });
  const enabled = JSON.parse(JSON.stringify(policy())) as PolicyDto;
  expect(enabled).toMatchObject({ status: "enabled", version: 2 });
  expect(await store.setPolicyStatus(policy(), "suspended")).toEqual({
    status: "done",
  });
  expect(policy()).toMatchObject({ status: "suspended", version: 3 });
  // A delayed duplicate of the earlier enable (same key, same input) replays v2.
  const held = deferred<PolicyDto>();
  vi.spyOn(client, "setPolicyStatus").mockImplementationOnce(
    () => held.promise,
  );
  const late = store.setPolicyStatus(enabled, "enabled");
  held.resolve(enabled);
  await late;
  expect(policy()).toMatchObject({ status: "suspended", version: 3 });
  // The server also refuses a write prepared against the earlier version.
  vi.mocked(client.setPolicyStatus).mockRestore();
  const stale = await store.setPolicyStatus(enabled, "enabled");
  expect(stale.status === "error" && stale.error.code).toBe("stale_revision");
  expect(policy()).toMatchObject({ status: "suspended", version: 3 });
  expect(fixture.missions).toHaveLength(0);
});

it("erases visible scoped data when a read is no longer authenticated", async () => {
  const { fixture, client, store } = setup();
  const mission = fixture.add(SHOP, "Shop", "running", { seed: "claimed" });
  await store.setScope(ORG, SHOP, true);
  await store.selectMission(mission.id);
  expect(store.queue.items).toHaveLength(1);
  vi.spyOn(client, "list").mockRejectedValueOnce(
    new MissionError("unauthenticated"),
  );
  await store.loadMissions();
  expect(store.missions.items).toHaveLength(0);
  expect(store.queue.items).toHaveLength(0);
  expect(store.view).toBeNull();
  expect(store.announcement).toMatch(/Authentication is required/);
});

it("hides membership: an outsider sees not found, never data", async () => {
  const { fixture, store } = setup({ role: "none" });
  fixture.add(SHOP, "Shop", "running");
  await store.setScope(ORG, SHOP, false);
  expect(store.missions.items).toHaveLength(0);
  expect(store.errors.missions?.code).toBe("not_found");
});

it("refuses mutations without write authority and sends nothing", async () => {
  const { fixture, store } = setup({ role: "reader" });
  fixture.add(SHOP, "Shop", "running");
  await store.setScope(ORG, SHOP, false);
  const before = fixture.requests.length;
  const outcome = await store.runPreview({ objective: "x" }, false);
  expect(outcome.status === "error" && outcome.error.code).toBe("forbidden");
  expect(fixture.requests).toHaveLength(before);
});

const WORK = {
  objective: "New work",
  environment_id: ENV,
  estimate: { worker_slots: 1 },
};
/** Holds a response until released; rejects on abort unless abort is ignored. */
function hold<T>(signal: AbortSignal | undefined, value: Promise<T>) {
  return new Promise<T>((resolve, reject) => {
    value.then(resolve, reject);
    signal?.addEventListener("abort", () =>
      reject(new DOMException("aborted", "AbortError")),
    );
  });
}
const modes = [
  ["real abort", false],
  ["ignored abort", true],
] as const;

it.each(modes)(
  "releases the create flag and allows a second action (%s)",
  async (_, ignored) => {
    if (ignored) ignoreAbort();
    const { fixture, store } = setup();
    await store.setScope(ORG, SHOP, true);
    expect(await store.createMission(WORK, false)).toEqual({ status: "done" });
    expect(store.pending).toBe("");
    expect(store.missionId).toBe(fixture.missions[0].id);
    expect(store.view?.mission.state.objective).toBe("New work");
    expect(await store.runPreview(WORK, false)).toEqual({ status: "done" });
    expect(store.pending).toBe("");
    expect(store.preview).not.toBeNull();
  },
);

it.each(modes)(
  "selecting during a pending command leaves no stuck flag (%s)",
  async (_, ignored) => {
    if (ignored) ignoreAbort();
    const { fixture, client, store } = setup();
    const a = fixture.add(SHOP, "A", "running");
    const b = fixture.add(SHOP, "B", "running");
    await store.setScope(ORG, SHOP, true);
    await store.selectMission(a.id);
    const held = deferred<CommandResult>();
    const real = client.command.bind(client);
    vi.spyOn(client, "command")
      .mockImplementationOnce(async (...args) => {
        await held.promise;
        return real(...args);
      })
      .mockImplementation(real);
    const pause = store.command("pause", { expected_revision: 3 });
    expect(store.pending).toMatch(/^pause/);
    await store.selectMission(b.id);
    held.resolve(undefined as never);
    expect(await pause).toEqual({ status: "discarded" });
    expect(store.pending).toBe("");
    expect(store.view?.mission.state.objective).toBe("B");
    expect(store.announcement).toBe("");
    // The write was not aborted by the selection, and the next one runs.
    expect(a.state.state).toBe("paused");
    expect(await store.command("pause", { expected_revision: 3 })).toEqual({
      status: "done",
    });
    expect(store.view?.mission.state.state).toBe("paused");
    expect(store.pending).toBe("");
  },
);

it.each(modes)(
  "selecting during timeline paging releases the paging flag (%s)",
  async (_, ignored) => {
    if (ignored) ignoreAbort();
    const { fixture, client, store } = setup();
    const a = fixture.add(SHOP, "A", "running");
    const b = fixture.add(SHOP, "B", "running");
    await store.setScope(ORG, SHOP, true);
    await store.selectMission(a.id);
    store.historyNext = 1;
    const held = deferred<{ items: never[]; next: number | null }>();
    const real = client.history.bind(client);
    vi.spyOn(client, "history")
      .mockImplementationOnce((_s, _m, _a, signal) =>
        hold(signal, held.promise),
      )
      .mockImplementation(real);
    const paging = store.moreTimeline("history");
    expect(store.morePending).toBe(true);
    await store.selectMission(b.id);
    held.resolve({ items: [], next: 7 });
    await paging;
    expect(store.morePending).toBe(false);
    expect(store.historyNext).toBeNull();
    expect(store.view?.mission.state.objective).toBe("B");
  },
);

it.each(modes)(
  "a late page from an older paging call never clears a newer one (%s)",
  async (_, ignored) => {
    if (ignored) ignoreAbort();
    const { fixture, client, store } = setup();
    fixture.add(SHOP, "A", "running");
    await store.setScope(ORG, SHOP, true);
    store.missions = { ...store.missions, next_cursor: "c1" };
    type Page = Awaited<ReturnType<MissionClient["list"]>>;
    const first = deferred<Page>();
    const blocker = deferred<Page>();
    const real = client.list.bind(client);
    const list = vi
      .spyOn(client, "list")
      .mockImplementationOnce((_s, _f, _c, signal) =>
        hold(signal, first.promise),
      )
      .mockImplementation(real);
    const old = store.more("missions");
    await store.setScope(ORG, BOOKING, true);
    await store.setScope(ORG, SHOP, true);
    store.missions = { ...store.missions, next_cursor: "c1" };
    list.mockImplementationOnce((_s, _f, _c, signal) =>
      hold(signal, blocker.promise),
    );
    const fresh = store.more("missions");
    expect(store.morePending).toBe(true);
    first.resolve({ items: [], next_cursor: null });
    await old;
    expect(store.morePending).toBe(true);
    blocker.resolve({ items: [], next_cursor: null });
    await fresh;
    expect(store.morePending).toBe(false);
  },
);

it.each(modes)(
  "scope A-B-A while the post-create refresh is held: no stale selection (%s)",
  async (_, ignored) => {
    if (ignored) ignoreAbort();
    const { client, store } = setup();
    await store.setScope(ORG, SHOP, true);
    const held = deferred<Awaited<ReturnType<MissionClient["list"]>>>();
    const real = client.list.bind(client);
    let reached!: () => void;
    const waiting = new Promise<void>((done) => (reached = done));
    vi.spyOn(client, "list")
      .mockImplementationOnce((_s, _f, _c, signal) => {
        reached();
        return hold(signal, held.promise);
      })
      .mockImplementation(real);
    const create = store.createMission(WORK, false);
    await waiting;
    await store.setScope(ORG, BOOKING, true);
    await store.setScope(ORG, SHOP, true);
    held.resolve({ items: [], next_cursor: null });
    expect(await create).toEqual({ status: "discarded" });
    expect(store.missionId).toBe("");
    expect(store.view).toBeNull();
    expect(store.admission).toBeNull();
    expect(store.announcement).toBe("");
    expect(store.pending).toBe("");
    expect(store.missions.items.map((m) => m.objective)).toEqual(["New work"]);
  },
);

it("a manual selection during creation wins over the admitted mission", async () => {
  const { fixture, client, store } = setup();
  const other = fixture.add(SHOP, "Other", "running");
  await store.setScope(ORG, SHOP, true);
  const held = deferred<Awaited<ReturnType<MissionClient["list"]>>>();
  const real = client.list.bind(client);
  let reached!: () => void;
  const waiting = new Promise<void>((done) => (reached = done));
  vi.spyOn(client, "list")
    .mockImplementationOnce((_s, _f, _c, signal) => {
      reached();
      return hold(signal, held.promise);
    })
    .mockImplementation(real);
  const create = store.createMission(WORK, false);
  await waiting;
  await store.selectMission(other.id);
  held.resolve({ items: [], next_cursor: null });
  expect(await create).toEqual({ status: "done" });
  expect(store.missionId).toBe(other.id);
  expect(store.view?.mission.state.objective).toBe("Other");
  expect(store.pending).toBe("");
});

it.each(modes)(
  "a command's final announcement is dropped after another mission is selected (%s)",
  async (_, ignored) => {
    if (ignored) ignoreAbort();
    const { fixture, client, store } = setup();
    const a = fixture.add(SHOP, "A", "running");
    const b = fixture.add(SHOP, "B", "running");
    await store.setScope(ORG, SHOP, true);
    await store.selectMission(a.id);
    const held = deferred<Awaited<ReturnType<MissionClient["list"]>>>();
    const real = client.list.bind(client);
    let reached!: () => void;
    const waiting = new Promise<void>((done) => (reached = done));
    vi.spyOn(client, "list")
      .mockImplementationOnce(async (...args) => {
        reached();
        await held.promise;
        return real(...args);
      })
      .mockImplementation(real);
    const pause = store.command("pause", { expected_revision: 3 });
    await waiting;
    await store.selectMission(b.id);
    held.resolve({ items: [], next_cursor: null });
    expect(await pause).toEqual({ status: "discarded" });
    expect(store.announcement).not.toMatch(/Mission is paused/);
    expect(store.view?.mission.state.objective).toBe("B");
    expect(store.pending).toBe("");
  },
);

it("sets stale only while the same mission is still shown", async () => {
  ignoreAbort();
  const { fixture, client, store } = setup();
  const a = fixture.add(SHOP, "A", "running");
  const b = fixture.add(SHOP, "B", "running");
  await store.setScope(ORG, SHOP, true);
  await store.selectMission(a.id);
  fixture.bump(a);
  const held = deferred<MissionView>();
  const real = client.get.bind(client);
  let reached!: () => void;
  const waiting = new Promise<void>((done) => (reached = done));
  vi.spyOn(client, "get")
    .mockImplementationOnce(async (...args) => {
      reached();
      await held.promise;
      return real(...args);
    })
    .mockImplementation(real);
  const pause = store.command("pause", { expected_revision: 3 });
  await waiting;
  await store.selectMission(b.id);
  held.resolve(undefined as never);
  expect(await pause).toEqual({ status: "discarded" });
  expect(store.stale).toBe(false);
  expect(store.pending).toBe("");
});

it.each(modes)(
  "lost access erases all scoped state and late reads (%s)",
  async (_, ignored) => {
    if (ignored) ignoreAbort();
    const { fixture, client, store } = setup();
    fixture.addPolicy(SHOP, "release-check", "enabled");
    await store.setScope(ORG, SHOP, true);
    await store.createMission(WORK, false);
    await store.runPreview(WORK, false);
    expect(store.preview).not.toBeNull();
    expect(store.admission).not.toBeNull();
    expect(store.queue.items.length + store.policies.length).toBeGreaterThan(0);
    expect(store.productStatus).not.toBeNull();
    const late = deferred<Awaited<ReturnType<MissionClient["status"]>>>();
    vi.spyOn(client, "status").mockImplementationOnce((_s, signal) =>
      hold(signal, late.promise),
    );
    const reading = store.loadStatus();
    vi.spyOn(client, "list").mockRejectedValueOnce(
      new MissionError("forbidden"),
    );
    await store.loadMissions();
    expect(store.missions.items).toHaveLength(0);
    expect(store.queue.items).toHaveLength(0);
    expect(store.policies).toHaveLength(0);
    expect(store.productStatus).toBeNull();
    expect(store.preview).toBeNull();
    expect(store.admission).toBeNull();
    expect(store.view).toBeNull();
    expect(store.missionId).toBe("");
    expect(store.pending).toBe("");
    expect(store.errors.missions?.code).toBe("forbidden");
    expect(store.announcement).toBe(new MissionError("forbidden").message);
    late.resolve({} as never);
    await reading;
    expect(store.productStatus).toBeNull();
  },
);

it("lost access is honoured even when only policies were visible", async () => {
  const { fixture, client, store } = setup();
  fixture.addPolicy(SHOP, "release-check", "enabled");
  await store.setScope(ORG, SHOP, true);
  expect(store.missions.items).toHaveLength(0);
  expect(store.policies).toHaveLength(1);
  vi.spyOn(client, "list").mockRejectedValueOnce(new MissionError("not_found"));
  await store.loadMissions();
  expect(store.policies).toHaveLength(0);
  expect(store.productStatus).toBeNull();
  expect(store.errors.missions?.code).toBe("not_found");
});

it("announces that revocation cancels policy-only missions and reads them", async () => {
  const { fixture, store } = setup();
  fixture.addPolicy(SHOP, "release-check", "enabled");
  const owned = fixture.add(SHOP, "Policy work", "running");
  owned.state = {
    ...owned.state,
    origins: [{ kind: "policy", policy_id: "release-check" }],
  };
  const shared = fixture.add(SHOP, "Shared work", "running");
  await store.setScope(ORG, SHOP, true);
  await store.selectMission(owned.id);
  const policy = store.policies[0];
  expect(await store.setPolicyStatus(policy, "revoked")).toEqual({
    status: "done",
  });
  expect(store.announcement).toMatch(
    /revoked at control version 2\. Revocation is final and cancels missions no remaining origin authorizes/,
  );
  expect(store.announcement).not.toMatch(/not changed|keep their state/);
  expect(store.view?.mission.state.state).toBe("cancelled");
  const states = Object.fromEntries(
    store.missions.items.map((m) => [m.objective, m.state]),
  );
  expect(states).toEqual({
    "Policy work": "cancelled",
    "Shared work": "running",
  });
  expect(shared.state.state).toBe("running");
});

it("reports a lost product scope once, after erasing mission state", async () => {
  const fixture = missionFixture();
  const client = new MissionClient(fixture.fetcher);
  const lost = vi.fn();
  const store = new MissionStore(client, lost);
  const mission = fixture.add(SHOP, "Shop", "running", { seed: "claimed" });
  await store.setScope(ORG, SHOP, false);
  await store.selectMission(mission.id);
  expect(lost).not.toHaveBeenCalled();
  vi.spyOn(client, "list").mockRejectedValueOnce(new MissionError("not_found"));
  await store.loadMissions();
  expect(store.queue.items).toHaveLength(0);
  expect(store.view).toBeNull();
  expect(lost).toHaveBeenCalledTimes(1);
});

// -- revoked scope during detail refresh, timeline paging and writes (#69) ----------

function watched(options = {}) {
  const fixture = missionFixture(options);
  const client = new MissionClient(fixture.fetcher);
  const lost = vi.fn();
  return { fixture, client, lost, store: new MissionStore(client, lost) };
}
async function opened(options = {}) {
  const env = watched(options);
  const other = env.fixture.add(SHOP, "Other", "running", { seed: "claimed" });
  const mission = env.fixture.add(SHOP, "Shop", "running", { seed: "claimed" });
  await env.store.setScope(ORG, SHOP, true);
  await env.store.selectMission(mission.id);
  expect(env.store.view?.mission.mission_id).toBe(mission.id);
  expect(env.store.history.length).toBeGreaterThan(0);
  return { ...env, mission, other };
}
function expectErased(store: MissionStore) {
  expect(store.view).toBeNull();
  expect(store.missionId).toBe("");
  expect(store.history).toEqual([]);
  expect(store.activity).toEqual([]);
  expect(store.missions.items).toEqual([]);
  expect(store.queue.items).toEqual([]);
  expect(store.productStatus).toBeNull();
}

it("erases the detail and refreshes the session when Refresh meets a revoked grant", async () => {
  ignoreAbort();
  const { fixture, client, lost, store } = await opened();
  // A refresh started before the revocation answers late with the old view.
  const old = deferred<MissionView>();
  const real = client.get.bind(client);
  vi.spyOn(client, "get")
    .mockImplementationOnce(() => old.promise)
    .mockImplementation(real);
  const early = store.refreshMission();
  fixture.role.value = "none"; // The grant is revoked on the server.
  await store.refreshMission(); // The visible Refresh button, nothing else.
  expectErased(store);
  expect(store.errors.missions?.code).toBe("not_found");
  expect(lost).toHaveBeenCalledTimes(1);
  old.resolve(fixture.view(fixture.missions[1]!) as unknown as MissionView);
  await early;
  expectErased(store);
  expect(lost).toHaveBeenCalledTimes(1);
});

it("erases the detail when a timeline page meets a revoked grant, and drops a late page", async () => {
  ignoreAbort();
  const { fixture, client, lost, store } = await opened();
  const first = await client.history(store.scope, store.missionId, 0);
  store.historyNext = first.items.at(-1)!.revision; // Pretend more pages exist.
  const held = deferred<Awaited<ReturnType<MissionClient["history"]>>>();
  const real = client.history.bind(client);
  vi.spyOn(client, "history")
    .mockImplementationOnce(() => held.promise)
    .mockImplementation(real);
  const late = store.moreTimeline("history");
  fixture.role.value = "none";
  store.morePending = false; // Let a second page request run beside the held one.
  await store.moreTimeline("history");
  expectErased(store);
  expect(lost).toHaveBeenCalledTimes(1);
  held.resolve({ items: first.items, next: null });
  await late;
  expectErased(store);
  expect(lost).toHaveBeenCalledTimes(1);
});

it("treats a genuinely missing mission as that mission only", async () => {
  const { fixture, lost, store, other } = await opened();
  fixture.missions.splice(1, 1); // Removed on the server; the product stays visible.
  await store.refreshMission();
  expect(store.view).toBeNull();
  expect(store.missionId).toBe("");
  expect(store.history).toEqual([]);
  expect(store.errors.view?.code).toBe("not_found");
  expect(store.announcement).toMatch(/not available/);
  expect(store.missions.items.map((m) => m.mission_id)).toEqual([other.id]);
  expect(store.queue.items.length).toBeGreaterThan(0);
  expect(lost).not.toHaveBeenCalled();
});

it("erases scope when a write is answered not found after revocation", async () => {
  const { fixture, lost, store } = await opened();
  fixture.role.value = "none";
  const outcome = await store.command("pause", {
    expected_revision: store.view!.mission.state.revision,
  });
  expect(outcome).toEqual({ status: "discarded" });
  expectErased(store);
  expect(lost).toHaveBeenCalledTimes(1);
});

it("erases scope when a write applied before revocation cannot be read back", async () => {
  ignoreAbort();
  const { fixture, client, lost, store, mission } = await opened();
  const held = deferred<CommandResult>();
  vi.spyOn(client, "command").mockImplementationOnce(() => held.promise);
  const pause = store.command("pause", { expected_revision: 3 });
  fixture.role.value = "none";
  held.resolve({
    mission: fixture.snapshot({
      ...mission,
      state: { ...mission.state, state: "paused", revision: 9 },
    }) as never,
    event_id: null,
  });
  await pause;
  expectErased(store);
  expect(lost).toHaveBeenCalledTimes(1);
});

it("hides controls and refreshes the session when write authority is withdrawn", async () => {
  const { fixture, lost, store } = await opened();
  fixture.role.value = "reader"; // Demoted; reads stay allowed.
  const outcome = await store.command("pause", {
    expected_revision: store.view!.mission.state.revision,
  });
  expect(outcome.status === "error" && outcome.error.code).toBe("forbidden");
  expect(store.canWrite).toBe(false);
  expect(store.view).not.toBeNull();
  expect(lost).toHaveBeenCalledTimes(1);
});
