import { afterAll } from "vitest";
import { trackTimers } from "./timers";

// Vitest's happy-dom environment leaves the runtime's native timers on the
// global object, and happy-dom does not track them. When a timer outlives the
// last test of a file, the worker can finish before it fires, so a throw from
// it is never reported (issue #39). Wait for the timers that the file scheduled
// before it finishes. A throw then fails the run as an unhandled error, and a
// timer that never settles, such as a leaked interval, fails through the hook
// timeout instead of hanging.
//
// Setup files load after Vitest has captured its own timers, so its test and
// hook timeouts keep the native functions and are not tracked here.
const timers = trackTimers(globalThis);

afterAll(() => timers.settled());
