import { describe, expect, it } from "vitest";
import { createTimerTracker } from "./timers";

type Callback = (...args: unknown[]) => void;

// A manual scheduler: timers fire only when a test calls `fire`. Like the
// runtime's timer objects, its handles convert to a numeric id and have
// `close`, `[Symbol.dispose]` and `refresh` methods on their prototype.
// `refresh` starts a timer again unless it was cancelled.
function manualRuntime() {
  let nextId = 0;
  const timers = new Map<
    number,
    { run: () => void; repeats: boolean; handle: ManualTimer }
  >();
  const cancelled = new Set<number>();
  const calls: { method: string; receiver: unknown; args: unknown[] }[] = [];

  class ManualTimer {
    constructor(
      readonly id: number,
      private readonly entry: () => { run: () => void; repeats: boolean },
    ) {}
    [Symbol.toPrimitive]() {
      return this.id;
    }
    close(...args: unknown[]) {
      calls.push({ method: "close", receiver: this, args });
      clear(this.id);
      return this;
    }
    [Symbol.dispose](...args: unknown[]) {
      calls.push({ method: "dispose", receiver: this, args });
      clear(this.id);
    }
    refresh(...args: unknown[]) {
      calls.push({ method: "refresh", receiver: this, args });
      if (!cancelled.has(this.id)) {
        timers.set(this.id, { ...this.entry(), handle: this });
      }
      return this;
    }
  }

  const schedule =
    (repeats: boolean) =>
    (callback: Callback, _delay?: number, ...args: unknown[]) => {
      nextId += 1;
      const entry = { run: () => callback(...args), repeats };
      const handle = new ManualTimer(nextId, () => entry);
      timers.set(nextId, { ...entry, handle });
      return handle;
    };
  const immediate = (callback: Callback, ...args: unknown[]) =>
    schedule(false)(callback, undefined, ...args);
  function clear(handle: unknown) {
    const id = Number(handle);
    cancelled.add(id);
    timers.delete(id);
  }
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
  return { target, fire, scheduled: () => timers.size, calls };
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
    expect(Object.getPrototypeOf(handle)).toBe(Object.getPrototypeOf(next));
    expect(Object.keys(handle as object)).toEqual(Object.keys(next as object));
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

  describe("cancellation through the handle", () => {
    type Methods = {
      close(...args: unknown[]): unknown;
      [Symbol.dispose](...args: unknown[]): unknown;
      refresh(...args: unknown[]): unknown;
    };

    it.each([
      ["close", "setTimeout"],
      ["close", "setInterval"],
      ["dispose", "setTimeout"],
      ["dispose", "setInterval"],
      ["dispose", "setImmediate"],
    ] as const)("releases a timer cancelled by %s (%s)", async (how, kind) => {
      const { target, timers, scheduled, calls } = tracked();
      const schedule = target[kind] as (cb: Callback, ms?: number) => unknown;
      const handle = schedule(() => undefined, 10) as Methods;
      const settled = timers.settled();
      const result =
        how === "close" ? handle.close("x") : handle[Symbol.dispose]("x");
      expect(result).toBe(how === "close" ? handle : undefined);
      expect(calls).toEqual([{ method: how, receiver: handle, args: ["x"] }]);
      expect(scheduled()).toBe(0);
      expect(await isSettled(settled)).toBe(true);
    });

    it("calls the inherited method with the given receiver", () => {
      const { target, timers, calls } = tracked();
      const handle = target.setTimeout(() => undefined, 10) as Methods;
      const other = target.setTimeout(() => undefined, 10) as Methods;
      expect(handle.close.call(other)).toBe(other);
      expect(calls).toEqual([{ method: "close", receiver: other, args: [] }]);
      expect(timers.pending).toBe(1);
    });

    it("keeps cancellation idempotent across every cancel path", async () => {
      const { target, timers, native } = tracked();
      const handle = target.setTimeout(() => undefined, 10) as Methods;
      const other = target.setTimeout(() => undefined, 10);
      handle.close();
      handle[Symbol.dispose]();
      target.clearTimeout(handle);
      native.clearTimeout(Number(handle));
      expect(timers.pending).toBe(1);
      target.clearTimeout(other);
      expect(await isSettled(timers.settled())).toBe(true);
    });

    it("keeps tracking a timeout started again with refresh", async () => {
      const { target, fire, timers } = tracked();
      let runs = 0;
      const handle = target.setTimeout(() => (runs += 1), 10) as Methods;
      fire(handle);
      expect(timers.pending).toBe(0);
      expect(handle.refresh()).toBe(handle);
      expect(timers.pending).toBe(1);
      const settled = timers.settled();
      expect(await isSettled(settled)).toBe(false);
      fire(handle);
      expect(runs).toBe(2);
      expect(await isSettled(settled)).toBe(true);
    });

    it("does not track a refresh after any cancellation", () => {
      const { target, timers, scheduled } = tracked();
      const cancels = [
        (h: Methods) => h.close(),
        (h: Methods) => h[Symbol.dispose](),
        (h: Methods) => target.clearTimeout(h),
        (h: Methods) => target.clearTimeout(Number(h)),
      ];
      for (const cancel of cancels) {
        const handle = target.setTimeout(() => undefined, 10) as Methods;
        cancel(handle);
        handle.refresh();
      }
      expect(scheduled()).toBe(0);
      expect(timers.pending).toBe(0);
    });

    it("keeps an interval pending once across refresh", () => {
      const { target, timers } = tracked();
      const handle = target.setInterval(() => undefined, 10) as Methods;
      handle.refresh();
      expect(timers.pending).toBe(1);
      handle.close();
      expect(timers.pending).toBe(0);
    });

    it("adds only non-enumerable own methods and isolates handles", () => {
      const { target, native, timers } = tracked();
      const handle = target.setTimeout(() => undefined, 10) as Methods;
      const plain = native.setTimeout(() => undefined, 10) as Methods;
      expect(Object.keys(handle)).toEqual(Object.keys(plain));
      expect(handle.close).not.toBe(plain.close);
      expect(handle.close.name).toBe(plain.close.name);
      // A handle from the runtime functions is not tracked or changed.
      plain.close();
      expect(Object.getOwnPropertyNames(plain)).not.toContain("close");
      expect(timers.pending).toBe(1);
    });
  });

  describe("numeric ids and refresh", () => {
    type Methods = { close(): unknown; refresh(): unknown };

    it("does not release an unrelated timer through a stale id", () => {
      const { target, fire, timers } = tracked();
      const fired = target.setTimeout(() => undefined, 10) as Methods;
      const closed = target.setTimeout(() => undefined, 10) as Methods;
      const other = target.setTimeout(() => undefined, 10);
      fire(fired);
      closed.close();
      target.clearTimeout(Number(fired));
      target.clearTimeout(Number(closed));
      target.clearTimeout(Number(fired));
      expect(timers.pending).toBe(1);
      fired.refresh();
      expect(timers.pending).toBe(1);
      target.clearTimeout(other);
      expect(timers.pending).toBe(0);
    });

    it("releases a refreshed timeout cleared by its numeric id", async () => {
      const { target, fire, timers, scheduled } = tracked();
      const handle = target.setTimeout(() => undefined, 10) as Methods;
      fire(handle);
      handle.refresh();
      expect(timers.pending).toBe(1);
      target.clearTimeout(Number(handle));
      expect(scheduled()).toBe(0);
      expect(await isSettled(timers.settled())).toBe(true);
    });

    it("keeps tracking a timeout that refreshes itself in its callback", async () => {
      const { target, fire, timers } = tracked();
      let runs = 0;
      const handle = target.setTimeout(() => {
        runs += 1;
        if (runs === 1) handle.refresh();
        else throw new Error("second run");
      }, 10) as Methods;
      const settled = timers.settled();
      fire(handle);
      expect(timers.pending).toBe(1);
      expect(await isSettled(settled)).toBe(false);
      expect(() => fire(handle)).toThrow("second run");
      expect(await isSettled(settled)).toBe(true);
    });

    it("releases a timeout that refreshes and then cancels itself", async () => {
      const { target, fire, timers, scheduled } = tracked();
      const handle = target.setTimeout(() => {
        handle.refresh();
        handle.close();
      }, 10) as Methods;
      fire(handle);
      expect(scheduled()).toBe(0);
      expect(await isSettled(timers.settled())).toBe(true);
    });

    it("keeps an interval that refreshes in its callback pending once", () => {
      const { target, fire, timers } = tracked();
      const handle = target.setInterval(() => handle.refresh(), 10) as Methods;
      fire(handle);
      fire(handle);
      expect(timers.pending).toBe(1);
      handle.close();
      expect(timers.pending).toBe(0);
    });
  });
});

describe("createTimerTracker promise timers", () => {
  // A manual promise timer source: each promise settles only when a test
  // calls `resolve` or `reject`, and deferred releases run on `turn`.
  function manualPromises() {
    const settle: { resolve(v?: unknown): void; reject(e: unknown): void }[] =
      [];
    const start = (...args: unknown[]) =>
      new Promise((resolve, reject) => {
        settle.push({ resolve, reject });
        void args;
      });
    const deferred: (() => void)[] = [];
    const timers = createTimerTracker({ defer: (run) => deferred.push(run) });
    const turn = () => deferred.splice(0).forEach((run) => run());
    const scheduler = {
      name: "scheduler",
      wait(this: unknown, delay: number) {
        expect(this).toBe(scheduler);
        return start(delay);
      },
      yield() {
        return start();
      },
    };
    const iterator = {
      results: [] as { resolve(r: unknown): void; reject(e: unknown): void }[],
      returned: 0,
      next() {
        return new Promise((resolve, reject) =>
          iterator.results.push({ resolve, reject }),
        );
      },
      return() {
        iterator.returned += 1;
        // Bun 1.4.5 resolves return() with an empty object.
        return Promise.resolve({});
      },
    };
    const source = {
      setTimeout: start,
      setImmediate: start,
      setInterval: () => iterator,
      scheduler,
      other: 1,
    };
    type Wrapped = {
      setTimeout(...args: unknown[]): Promise<unknown>;
      setImmediate(...args: unknown[]): Promise<unknown>;
      setInterval(...args: unknown[]): AsyncIterableIterator<unknown> & {
        return(): Promise<unknown>;
      };
      scheduler: typeof scheduler;
    };
    const wrapped = timers.wrapPromises(source) as unknown as Wrapped;
    return { timers, wrapped, settle, turn, iterator, source };
  }

  it("resolves with the value and releases a turn after settling", async () => {
    const { timers, wrapped, settle, turn } = manualPromises();
    const promise = wrapped.setTimeout(10, "value");
    expect(timers.pending).toBe(1);
    settle[0].resolve("value");
    expect(await promise).toBe("value");
    expect(timers.pending).toBe(1);
    turn();
    expect(timers.pending).toBe(0);
  });

  it("rejects with the original error and leaves it unhandled for the caller", async () => {
    const { timers, wrapped, settle, turn } = manualPromises();
    const error = new Error("aborted");
    const promise = wrapped.setImmediate();
    settle[0].reject(error);
    await expect(promise).rejects.toBe(error);
    turn();
    expect(timers.pending).toBe(0);
  });

  it("does not track a promise timer that throws when it starts", () => {
    const timers = createTimerTracker();
    const wrapped = timers.wrapPromises({
      setTimeout: () => {
        throw new TypeError("bad delay");
      },
    }) as { setTimeout(): unknown };
    expect(() => wrapped.setTimeout()).toThrow("bad delay");
    expect(timers.pending).toBe(0);
  });

  it("wraps scheduler methods with their receiver and copies the rest", async () => {
    const { timers, wrapped, settle, turn, source } = manualPromises();
    expect(wrapped.scheduler.name).toBe("scheduler");
    expect(wrapped.scheduler).not.toBe(source.scheduler);
    const waited = wrapped.scheduler.wait(5);
    const yielded = wrapped.scheduler.yield();
    expect(timers.pending).toBe(2);
    settle.forEach((timer) => timer.resolve());
    await Promise.all([waited, yielded]);
    turn();
    expect(timers.pending).toBe(0);
    expect(Object.keys(timers.wrapPromises(source))).toEqual([
      "setTimeout",
      "setImmediate",
      "setInterval",
      "scheduler",
    ]);
  });

  it("keeps an interval pending until it is returned, lazily", async () => {
    const { timers, wrapped, iterator, turn } = manualPromises();
    const interval = wrapped.setInterval(10);
    expect(interval[Symbol.asyncIterator]()).toBe(interval);
    expect(iterator.results).toHaveLength(0);
    const next = interval.next();
    iterator.results[0].resolve({ done: false, value: "tick" });
    expect(await next).toEqual({ done: false, value: "tick" });
    turn();
    expect(timers.pending).toBe(1);
    await interval.return();
    expect(iterator.returned).toBe(1);
    turn();
    expect(timers.pending).toBe(0);
  });

  it("releases an interval when it is done or rejects", async () => {
    const { timers, wrapped, iterator, turn } = manualPromises();
    const done = wrapped.setInterval(10);
    const aborted = wrapped.setInterval(10);
    const finished = done.next();
    const failed = aborted.next();
    iterator.results[0].resolve({ done: true, value: undefined });
    const error = new Error("aborted");
    iterator.results[1].reject(error);
    await finished;
    await expect(failed).rejects.toBe(error);
    turn();
    expect(timers.pending).toBe(0);
  });

  it("stops an interval on break in for await", async () => {
    const { timers, wrapped, iterator, turn } = manualPromises();
    const loop = (async () => {
      for await (const value of wrapped.setInterval(10)) {
        expect(value).toBe("tick");
        break;
      }
    })();
    await Promise.resolve();
    iterator.results[0].resolve({ done: false, value: "tick" });
    await loop;
    expect(iterator.returned).toBe(1);
    turn();
    expect(timers.pending).toBe(0);
  });
});
