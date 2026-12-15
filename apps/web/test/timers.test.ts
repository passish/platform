import { describe, expect, it } from "vitest";
import { trackTimers } from "./timers";

type Callback = (...args: unknown[]) => void;

// A manual scheduler: timers fire only when a test calls `fire`.
function manualRuntime() {
  let nextId = 0;
  const timers = new Map<number, { run: () => void; repeats: boolean }>();
  const schedule =
    (repeats: boolean) =>
    (callback: Callback, _delay?: number, ...args: unknown[]) => {
      nextId += 1;
      timers.set(nextId, { run: () => callback(...args), repeats });
      return nextId;
    };
  const clear = (id: number) => void timers.delete(id);
  const target = {
    setTimeout: schedule(false),
    setInterval: schedule(true),
    clearTimeout: clear,
    clearInterval: clear,
  };
  function fire(id: unknown) {
    const timer = timers.get(id as number);
    if (!timer) throw new Error(`timer ${String(id)} is not scheduled`);
    if (!timer.repeats) timers.delete(id as number);
    timer.run();
  }
  return { target, fire };
}

async function isSettled(settled: Promise<void>) {
  let done = false;
  void settled.then(() => (done = true));
  await Promise.resolve();
  await Promise.resolve();
  return done;
}

describe("trackTimers", () => {
  it("settles at once when no timer is pending", async () => {
    const { target } = manualRuntime();
    const timers = trackTimers(target);
    expect(timers.pending).toBe(0);
    expect(await isSettled(timers.settled())).toBe(true);
  });

  it("waits for a timeout until its callback has run", async () => {
    const { target, fire } = manualRuntime();
    const timers = trackTimers(target);
    const calls: unknown[] = [];
    const id = target.setTimeout((value) => calls.push(value), 50, "arg");
    const settled = timers.settled();
    expect(timers.pending).toBe(1);
    expect(await isSettled(settled)).toBe(false);
    fire(id);
    expect(calls).toEqual(["arg"]);
    expect(timers.pending).toBe(0);
    expect(await isSettled(settled)).toBe(true);
  });

  it("releases a cleared timeout without running it", async () => {
    const { target } = manualRuntime();
    const timers = trackTimers(target);
    let ran = false;
    const id = target.setTimeout(() => (ran = true), 1000);
    const settled = timers.settled();
    target.clearTimeout(id);
    expect(ran).toBe(false);
    expect(await isSettled(settled)).toBe(true);
  });

  it("keeps waiting while a timeout schedules another", async () => {
    const { target, fire } = manualRuntime();
    const timers = trackTimers(target);
    let second: unknown;
    const first = target.setTimeout(() => {
      second = target.setTimeout(() => undefined, 0);
    }, 0);
    const settled = timers.settled();
    fire(first);
    expect(timers.pending).toBe(1);
    expect(await isSettled(settled)).toBe(false);
    fire(second);
    expect(await isSettled(settled)).toBe(true);
  });

  it("releases a timeout whose callback throws", async () => {
    const { target, fire } = manualRuntime();
    const timers = trackTimers(target);
    const id = target.setTimeout(() => {
      throw new Error("timer failure");
    }, 50);
    const settled = timers.settled();
    expect(() => fire(id)).toThrow("timer failure");
    expect(await isSettled(settled)).toBe(true);
  });

  it("waits for an interval until it is cleared", async () => {
    const { target, fire } = manualRuntime();
    const timers = trackTimers(target);
    let runs = 0;
    const id = target.setInterval(() => (runs += 1), 10);
    const settled = timers.settled();
    fire(id);
    fire(id);
    expect(runs).toBe(2);
    expect(await isSettled(settled)).toBe(false);
    target.clearInterval(id);
    expect(await isSettled(settled)).toBe(true);
  });

  it("ignores clearing an unknown handle", () => {
    const { target } = manualRuntime();
    const timers = trackTimers(target);
    target.setTimeout(() => undefined, 10);
    target.clearTimeout(12345);
    expect(timers.pending).toBe(1);
  });

  it("passes string callbacks through untracked", () => {
    const { target } = manualRuntime();
    const timers = trackTimers(target);
    (target.setTimeout as unknown as (code: string) => unknown)("void 0");
    expect(timers.pending).toBe(0);
  });
});
