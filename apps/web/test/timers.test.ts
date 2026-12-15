import { describe, expect, it } from "vitest";
import { createTimerTracker } from "./timers";

type Callback = (...args: unknown[]) => void;

// A manual scheduler: timers fire only when a test calls `fire`. Its handles
// are objects that convert to a numeric id, like the runtime's timer objects.
function manualRuntime() {
  let nextId = 0;
  const timers = new Map<number, { run: () => void; repeats: boolean }>();
  const schedule =
    (repeats: boolean) =>
    (callback: Callback, _delay?: number, ...args: unknown[]) => {
      nextId += 1;
      const id = nextId;
      timers.set(id, { run: () => callback(...args), repeats });
      return { id, [Symbol.toPrimitive]: () => id };
    };
  const immediate = (callback: Callback, ...args: unknown[]) =>
    schedule(false)(callback, undefined, ...args);
  const clear = (handle: unknown) => void timers.delete(Number(handle));
  const target = {
    setTimeout: schedule(false),
    setInterval: schedule(true),
    setImmediate: immediate,
    clearTimeout: clear,
    clearInterval: clear,
    clearImmediate: clear,
  };
  function fire(handle: unknown) {
    const id = Number(handle);
    const timer = timers.get(id);
    if (!timer) throw new Error(`timer ${id} is not scheduled`);
    if (!timer.repeats) timers.delete(id);
    timer.run();
  }
  return { target, fire, scheduled: () => timers.size };
}

// Installs the tracker on a manual runtime, as the setup file does on the
// global object.
function tracked() {
  const runtime = manualRuntime();
  const timers = createTimerTracker();
  const native = { ...runtime.target };
  Object.assign(runtime.target, timers.wrap(runtime.target));
  return { ...runtime, timers, native };
}

async function isSettled(settled: Promise<void>) {
  let done = false;
  void settled.then(() => (done = true));
  await Promise.resolve();
  await Promise.resolve();
  return done;
}

describe("createTimerTracker", () => {
  it("settles at once when no timer is pending", async () => {
    const { timers } = tracked();
    expect(timers.pending).toBe(0);
    expect(await isSettled(timers.settled())).toBe(true);
  });

  it("waits for a timeout until its callback has run", async () => {
    const { target, fire, timers } = tracked();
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
    const { target, timers } = tracked();
    let ran = false;
    const id = target.setTimeout(() => (ran = true), 1000);
    const settled = timers.settled();
    target.clearTimeout(id);
    expect(ran).toBe(false);
    expect(await isSettled(settled)).toBe(true);
  });

  it("keeps waiting while a timeout schedules another", async () => {
    const { target, fire, timers } = tracked();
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
    const { target, fire, timers } = tracked();
    const id = target.setTimeout(() => {
      throw new Error("timer failure");
    }, 50);
    const settled = timers.settled();
    expect(() => fire(id)).toThrow("timer failure");
    expect(await isSettled(settled)).toBe(true);
  });

  it("waits for an interval until it is cleared", async () => {
    const { target, fire, timers } = tracked();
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
    const { target, timers } = tracked();
    target.setTimeout(() => undefined, 10);
    target.clearTimeout(12345);
    target.clearTimeout(undefined);
    expect(timers.pending).toBe(1);
  });

  it("passes string callbacks through untracked", () => {
    const { target, timers } = tracked();
    (target.setTimeout as unknown as (code: string) => unknown)("void 0");
    expect(timers.pending).toBe(0);
  });

  it("waits for an immediate and passes its arguments", async () => {
    const { target, fire, timers } = tracked();
    const calls: unknown[] = [];
    const id = target.setImmediate((value) => calls.push(value), "arg");
    const settled = timers.settled();
    expect(await isSettled(settled)).toBe(false);
    fire(id);
    expect(calls).toEqual(["arg"]);
    expect(await isSettled(settled)).toBe(true);
  });

  it("releases a cleared immediate", async () => {
    const { target, timers } = tracked();
    target.clearImmediate(target.setImmediate(() => undefined));
    expect(await isSettled(timers.settled())).toBe(true);
  });

  it("returns the runtime's handle", () => {
    const { target, native } = tracked();
    const handle = target.setTimeout(() => undefined, 10);
    const next = native.setTimeout(() => undefined, 10);
    expect(Number(next)).toBe(Number(handle) + 1);
    expect(Object.keys(handle as object)).toEqual(["id"]);
  });

  it("releases a timer cleared by its numeric id", async () => {
    const { target, timers, scheduled } = tracked();
    const id = target.setTimeout(() => undefined, 10);
    target.clearTimeout(Number(id));
    expect(scheduled()).toBe(0);
    expect(await isSettled(timers.settled())).toBe(true);
  });

  it("shares pending timers between wrapped sources", async () => {
    const { target, timers, native } = tracked();
    const early = target.setTimeout(() => undefined, 10);
    // A second source, such as an imported timers module, with the same
    // runtime functions, wrapped later.
    const imported = timers.wrap(native) as typeof native;
    expect(timers.pending).toBe(1);
    const settled = timers.settled();
    imported.clearTimeout(early);
    target.clearTimeout(imported.setTimeout(() => undefined, 10));
    imported.clearInterval(target.setInterval(() => undefined, 10));
    imported.clearImmediate(target.setImmediate(() => undefined));
    expect(timers.pending).toBe(0);
    expect(await isSettled(settled)).toBe(true);
    imported.setTimeout(() => undefined, 10);
    expect(timers.pending).toBe(1);
  });

  it("wraps only the timer functions a source has, without changing it", () => {
    const timers = createTimerTracker();
    const setTimeout = () => 1;
    const source = { setTimeout, other: 1 } as Record<string, unknown>;
    const wrapped = timers.wrap(source);
    expect(Object.keys(wrapped)).toEqual(["setTimeout"]);
    expect(wrapped.setTimeout).not.toBe(setTimeout);
    expect(source).toEqual({ setTimeout, other: 1 });
  });
});
