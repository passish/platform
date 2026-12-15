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
}

/**
 * Creates a tracker for timers scheduled through the functions it wraps. All
 * wrapped functions share one pending set, so a timer can be cleared through
 * any wrapped clear function, as the runtime allows.
 *
 * A timeout or immediate stays pending until its callback has returned or
 * thrown, so a timer that it schedules keeps the set non-empty. An interval
 * stays pending until it is cleared. Handles, callback arguments and return
 * values are passed through unchanged. String callbacks are passed through
 * untracked.
 */
export function createTimerTracker(): TimerTracker {
  const pending = new Set<Handle>();
  // Runtime timer objects convert to a numeric id that the clear functions
  // also accept, so `clearTimeout(Number(handle))` must release the handle.
  const byId = new Map<unknown, Handle>();
  const waiting: (() => void)[] = [];

  function release(handle: Handle) {
    const tracked = pending.has(handle) ? handle : byId.get(handle);
    if (!pending.delete(tracked)) return;
    byId.delete(primitive(tracked));
    if (pending.size === 0) waiting.splice(0).forEach((resolve) => resolve());
  }

  function track(handle: Handle) {
    pending.add(handle);
    const id = primitive(handle);
    if (id !== handle) byId.set(id, handle);
  }

  function tracked(schedule: Schedule, repeats: boolean): Schedule {
    return (callback, delay, ...args) => {
      if (typeof callback !== "function") {
        return schedule(callback, delay, ...args);
      }
      const handle = schedule(
        (...callbackArgs: unknown[]) => {
          try {
            callback(...callbackArgs);
          } finally {
            if (!repeats) release(handle);
          }
        },
        delay,
        ...args,
      );
      track(handle);
      return handle;
    };
  }

  function untracked(clear: Clear): Clear {
    return (handle) => {
      release(handle);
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
