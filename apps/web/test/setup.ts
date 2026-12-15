import { afterAll, vi } from "vitest";
import {
  createTimerTracker,
  type PromiseTimerSource,
  type TimerSource,
} from "./timers";

// Vitest's happy-dom environment leaves the runtime's native timers on the
// global object, and happy-dom does not track them. When a timer outlives the
// last test of a file, the worker can finish before it fires, so a throw from
// it is never reported (issues #39 and #55). Wait for the timers that the file
// scheduled before it finishes. A throw then fails the run as an unhandled
// error, and a timer that never settles, such as a leaked interval, fails
// through the hook timeout instead of hanging.
//
// Setup files load after Vitest has captured its own timers, so its test and
// hook timeouts keep the native functions and are not tracked here.
//
// Promise timers are released one event-loop turn after they settle, through
// the runtime's own setImmediate taken here, before it is wrapped. By then a
// rejection from the code that awaited them has been reported.
const nativeSetImmediate = globalThis.setImmediate;
const timers = createTimerTracker({
  defer: (run) => void nativeSetImmediate(run),
});

// The global timers, including setImmediate.
Object.assign(globalThis, timers.wrap(globalThis as TimerSource));

// The same timers imported from the timers module, by named, namespace or
// default import, with or without the `node:` prefix: Vitest resolves both
// names to this one mock. A module mock in a setup file applies to every test
// file. It wraps the module's own functions rather than the global ones, so
// fake timers keep their behavior for both. The runtime's module object is not
// changed.
vi.mock("node:timers", async (importActual) => tracked(await importActual()));

// The promise timers, from `node:timers/promises`, `timers/promises` or the
// `promises` property of the timers module, by any import form.
vi.mock("node:timers/promises", async (importActual) =>
  trackedPromises(await importActual()),
);

type Module<T> = T & { default?: T };
type TimersModule = TimerSource & { promises?: PromiseTimerSource };

function tracked(actual: Module<TimersModule>) {
  const withPromises = (source: TimersModule) => ({
    ...source,
    ...timers.wrap(source),
    ...(source.promises && {
      promises: { ...source.promises, ...timers.wrapPromises(source.promises) },
    }),
  });
  return {
    ...withPromises(actual),
    default: actual.default && withPromises(actual.default),
  };
}

function trackedPromises(actual: Module<PromiseTimerSource>) {
  return {
    ...actual,
    ...timers.wrapPromises(actual),
    default: actual.default && {
      ...actual.default,
      ...timers.wrapPromises(actual.default),
    },
  };
}

afterAll(() => timers.settled());
