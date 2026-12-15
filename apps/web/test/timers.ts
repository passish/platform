// Timer handles are numbers in the DOM types and objects in the runtime.
type Handle = unknown;
type Schedule = (
  callback: TimerHandler,
  delay?: number,
  ...args: unknown[]
) => Handle;
type Clear = (handle?: Handle) => void;

export interface TimerGlobals {
  setTimeout: unknown;
  setInterval: unknown;
  clearTimeout: unknown;
  clearInterval: unknown;
}

export interface TrackedTimers {
  /** Number of timeouts not yet run or cleared, plus intervals not cleared. */
  readonly pending: number;
  /** Resolves once no tracked timer is pending. */
  settled(): Promise<void>;
}

/**
 * Replaces the timer functions of `target` with wrappers that record which
 * timers are still pending. A timeout stays pending until its callback has
 * returned or thrown, so a timer that it schedules keeps the set non-empty. An
 * interval stays pending until it is cleared. String callbacks are passed
 * through untracked.
 */
export function trackTimers(target: TimerGlobals): TrackedTimers {
  const native = {
    setTimeout: target.setTimeout as Schedule,
    setInterval: target.setInterval as Schedule,
    clearTimeout: target.clearTimeout as Clear,
    clearInterval: target.clearInterval as Clear,
  };
  const pending = new Set<Handle>();
  const waiting: (() => void)[] = [];

  function release(handle: Handle) {
    if (pending.delete(handle) && pending.size === 0) {
      waiting.splice(0).forEach((resolve) => resolve());
    }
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
      pending.add(handle);
      return handle;
    };
  }

  function untracked(clear: Clear): Clear {
    return (handle) => {
      release(handle);
      clear(handle);
    };
  }

  Object.assign(target, {
    setTimeout: tracked(native.setTimeout, false),
    setInterval: tracked(native.setInterval, true),
    clearTimeout: untracked(native.clearTimeout),
    clearInterval: untracked(native.clearInterval),
  });

  return {
    get pending() {
      return pending.size;
    },
    settled() {
      if (pending.size === 0) return Promise.resolve();
      return new Promise((resolve) => waiting.push(resolve));
    },
  };
}
