import { createRequire } from "node:module";
import { expect, it } from "vitest";

// Known gap: a module loaded by the runtime rather than by Vitest, here through
// require, gets the runtime's timers module, so this late throw is lost.
const timers = createRequire(import.meta.url)("node:timers") as {
  setTimeout: (callback: () => void, delay: number) => unknown;
};

it("schedules a throw through a required timers module after the last test", () => {
  timers.setTimeout(() => {
    throw new Error("late require probe");
  }, 50);
  expect(true).toBe(true);
});
