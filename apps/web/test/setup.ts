import { afterAll, vi } from "vitest";
import { createTimerTracker, type TimerSource } from "./timers";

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
const timers = createTimerTracker();

// The global timers, including setImmediate.
Object.assign(globalThis, timers.wrap(globalThis as TimerSource));

// The same timers imported from the timers module, by named, namespace or
// default import, with or without the `node:` prefix: Vitest resolves both
// names to this one mock. A module mock in a setup file applies to every test
// file. It wraps the module's own functions rather than the global ones, so
// fake timers keep their behavior for both. The runtime's module object is not
// changed.
vi.mock("node:timers", async (importActual) => tracked(await importActual()));

function tracked(actual: TimerSource & { default?: TimerSource }) {
  return {
    ...actual,
    ...timers.wrap(actual),
    default: actual.default && {
      ...actual.default,
      ...timers.wrap(actual.default),
    },
  };
}

afterAll(() => timers.settled());
