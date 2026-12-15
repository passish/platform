// Timer handles are numbers in the DOM types and objects in the runtime.
type Handle = unknown;
type Schedule = (
  callback: TimerHandler,
  delay?: number,
  ...args: unknown[]
) => Handle;
type Clear = (handle?: Handle) => void;

const schedulers = {
  setTimeout: "once",
  setImmediate: "once",
  setInterval: "repeats",
} as const;
const clearers = ["clearTimeout", "clearInterval", "clearImmediate"] as const;

type TimerName = keyof typeof schedulers | (typeof clearers)[number];

/** An object that may hold timer functions, such as the global object. */
export type TimerSource = Partial<Record<TimerName, unknown>>;

/** An object that may hold promise timer functions, as `timers/promises` does. */
export type PromiseTimerSource = {
  setTimeout?: unknown;
  setImmediate?: unknown;
  setInterval?: unknown;
  scheduler?: unknown;
};

export interface TrackerOptions {
  /**
   * Runs a function in a later turn of the event loop. A promise timer is
   * released through it, so that a rejection from code that ran after the
   * promise settled has been reported before the tracker can settle.
   */
  defer?: (run: () => void) => void;
}

export interface TimerTracker {
  /** Number of timeouts and immediates not yet run or cleared, plus intervals not cleared. */
  readonly pending: number;
  /** Resolves once no tracked timer is pending. */
  settled(): Promise<void>;
  /**
   * Returns tracking versions of the timer functions that `source` has. The
   * other properties of `source` are not copied, and `source` is unchanged.
   */
  wrap(source: TimerSource): TimerSource;
  /**
   * Returns tracking versions of the promise timer functions that `source`
   * has: `setTimeout`, `setImmediate`, `setInterval` and `scheduler.wait` and
   * `scheduler.yield`. The other properties of `source` are not copied.
   */
  wrapPromises(source: PromiseTimerSource): PromiseTimerSource;
}

/**
 * Creates a tracker for timers scheduled through the functions it wraps. All
 * wrapped functions share one pending set, so a timer can be cleared through
 * any wrapped clear function, as the runtime allows.
 *
 * A timeout or immediate stays pending until its callback has returned or
 * thrown, so a timer that it schedules keeps the set non-empty. An interval
 * stays pending until it is cancelled. Handles, callback arguments and return
 * values are passed through unchanged. String callbacks are passed through
 * untracked.
 *
 * A timer can also be cancelled through its handle, with `close()` or
 * `[Symbol.dispose]()`, and a timeout that has run can be started again with
 * `refresh()`. So that the tracker sees these calls, each tracked handle gets
 * non-enumerable own methods of the same names. They call the handle's own
 * inherited method with the same receiver and arguments and return its
 * result. The handle stays the same object, and no prototype is changed.
 */
export function createTimerTracker({
  defer = (run) => run(),
}: TrackerOptions = {}): TimerTracker {
  const pending = new Set<Handle>();
  // Runtime timer objects convert to a numeric id that the clear functions
  // also accept, so `clearTimeout(Number(handle))` must release the handle,
  // and must also mark a timeout that has run as cancelled before a later
  // `refresh()`. The map holds handles weakly: an entry goes when its timer is
  // cancelled or its handle is collected.
  const byId = new Map<unknown, WeakRef<object>>();
  const forget = new FinalizationRegistry<unknown>((id) => {
    if (byId.get(id)?.deref() === undefined) byId.delete(id);
  });
  // The runtime does not start a cancelled timer again on `refresh()`.
  const cancelled = new WeakSet<object>();
  // A timeout whose callback is running, and those that called `refresh()`
  // from it, which the runtime runs again.
  const running = new Set<Handle>();
  const rearmed = new Set<Handle>();
  const waiting: (() => void)[] = [];

  function resolve(handle: Handle) {
    if (pending.has(handle)) return handle;
    return byId.get(handle)?.deref() ?? handle;
  }

  function release(handle: Handle) {
    if (!pending.delete(handle)) return;
    if (pending.size === 0) waiting.splice(0).forEach((done) => done());
  }

  function cancel(handle: Handle) {
    const timer = resolve(handle);
    if (typeof timer === "object" && timer !== null) {
      cancelled.add(timer);
      byId.delete(primitive(timer));
    }
    release(timer);
  }

  function track(handle: Handle) {
    pending.add(handle);
    const id = primitive(handle);
    if (typeof handle === "object" && handle !== null) {
      if (id !== handle) {
        byId.set(id, new WeakRef(handle));
        forget.register(handle, id);
      }
      observe(handle);
    }
  }

  function refreshed(handle: Handle) {
    if (cancelled.has(handle as object)) return;
    if (running.has(handle)) rearmed.add(handle);
    else pending.add(handle);
  }

  function observe(handle: object) {
    const methods: [string | symbol, (handle: Handle) => void][] = [
      ["close", cancel],
      [Symbol.dispose, cancel],
      ["refresh", refreshed],
    ];
    for (const [key, after] of methods) {
      const inherited: unknown = Reflect.get(handle, key);
      if (typeof inherited !== "function") continue;
      const method = function (this: unknown, ...args: unknown[]) {
        const result: unknown = Reflect.apply(inherited, this, args);
        after(this);
        return result;
      };
      Object.defineProperty(method, "name", { value: inherited.name });
      Object.defineProperty(handle, key, {
        value: method,
        writable: true,
        configurable: true,
        enumerable: false,
      });
    }
  }

  function tracked(schedule: Schedule, repeats: boolean): Schedule {
    return (callback, delay, ...args) => {
      if (typeof callback !== "function") {
        return schedule(callback, delay, ...args);
      }
      const handle = schedule(
        (...callbackArgs: unknown[]) => {
          running.add(handle);
          try {
            callback(...callbackArgs);
          } finally {
            running.delete(handle);
            if (!rearmed.delete(handle) && !repeats) release(handle);
          }
        },
        delay,
        ...args,
      );
      track(handle);
      return handle;
    };
  }

  // A promise timer is pending until its promise settles. The caller gets a
  // promise that settles the same way, so a rejection the caller does not
  // handle is still reported, with the original error.
  function settling(start: (...args: unknown[]) => unknown) {
    return (...args: unknown[]) => {
      const promise = Promise.resolve(start(...args));
      const token = {};
      pending.add(token);
      const done = () => defer(() => release(token));
      return promise.then(
        (value) => {
          done();
          return value;
        },
        (error: unknown) => {
          done();
          throw error;
        },
      );
    };
  }

  // An interval iterator starts its timer when it is created and is pending
  // until it finishes, is returned or rejects. Its methods are called only
  // when the caller calls them, so iteration stays lazy.
  function iterating(start: (...args: unknown[]) => unknown) {
    return (...args: unknown[]) => {
      const iterator = start(...args) as Record<PropertyKey, unknown>;
      const token = {};
      pending.add(token);
      let finished = false;
      const finish = () => {
        if (finished) return;
        finished = true;
        defer(() => release(token));
      };
      const step =
        (method: PropertyKey, ends: boolean) =>
        (...stepArgs: unknown[]) =>
          Promise.resolve(
            Reflect.apply(
              iterator[method] as (...args: unknown[]) => unknown,
              iterator,
              stepArgs,
            ),
          ).then(
            (result: unknown) => {
              if (ends || (result as { done?: unknown })?.done) finish();
              return result;
            },
            (error: unknown) => {
              finish();
              throw error;
            },
          );
      const wrapped: Record<PropertyKey, unknown> = {
        [Symbol.asyncIterator]() {
          return wrapped;
        },
      };
      for (const [method, ends] of [
        ["next", false],
        ["return", true],
        ["throw", true],
      ] as const) {
        if (typeof iterator[method] === "function") {
          wrapped[method] = step(method, ends);
        }
      }
      return wrapped;
    };
  }

  function untracked(clear: Clear): Clear {
    return (handle) => {
      cancel(handle);
      clear(handle);
    };
  }

  return {
    get pending() {
      return pending.size;
    },
    settled() {
      if (pending.size === 0) return Promise.resolve();
      return new Promise((resolve) => waiting.push(resolve));
    },
    wrap(source) {
      const wrapped: TimerSource = {};
      for (const [name, kind] of Object.entries(schedulers)) {
        const schedule = source[name as keyof typeof schedulers];
        if (typeof schedule === "function") {
          wrapped[name as TimerName] = tracked(
            schedule as Schedule,
            kind === "repeats",
          );
        }
      }
      for (const name of clearers) {
        const clear = source[name];
        if (typeof clear === "function") {
          wrapped[name] = untracked(clear as Clear);
        }
      }
      return wrapped;
    },
    wrapPromises(source) {
      const wrapped: PromiseTimerSource = {};
      const bound = (owner: object, name: string) => {
        const start = Reflect.get(owner, name);
        return typeof start === "function"
          ? (...args: unknown[]) => Reflect.apply(start, owner, args)
          : undefined;
      };
      for (const name of ["setTimeout", "setImmediate"] as const) {
        const start = bound(source, name);
        if (start) wrapped[name] = settling(start);
      }
      const interval = bound(source, "setInterval");
      if (interval) wrapped.setInterval = iterating(interval);
      const { scheduler } = source;
      if (typeof scheduler === "object" && scheduler !== null) {
        const tracked: Record<string, unknown> = { ...scheduler };
        for (const name of ["wait", "yield"]) {
          const start = bound(scheduler, name);
          if (start) tracked[name] = settling(start);
        }
        wrapped.scheduler = tracked;
      }
      return wrapped;
    },
  };
}

function primitive(handle: Handle): unknown {
  const toPrimitive =
    typeof handle === "object" && handle !== null
      ? (handle as { [Symbol.toPrimitive]?: unknown })[Symbol.toPrimitive]
      : undefined;
  return typeof toPrimitive === "function"
    ? toPrimitive.call(handle, "number")
    : handle;
}
