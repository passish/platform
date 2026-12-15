import { afterEach, expect, it, vi } from "vitest";
import { MissionClient, MissionError } from "./client";
import type { CommandResult, MissionView, PolicyDto } from "./client";
import { MissionStore } from "./store.svelte";
import { BOOKING, ORG, SHOP, missionFixture } from "./testing/fixture";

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
