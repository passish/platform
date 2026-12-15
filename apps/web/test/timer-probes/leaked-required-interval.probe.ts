import { createRequire } from "node:module";
import { expect, it } from "vitest";

const timers = createRequire(import.meta.url)("node:timers") as {
  setInterval: (callback: () => void, delay: number) => unknown;
};

// Issue #59: an interval from a required timers module is not tracked.
it("leaves a required interval running", () => {
  timers.setInterval(() => undefined, 10);
  expect(true).toBe(true);
});
