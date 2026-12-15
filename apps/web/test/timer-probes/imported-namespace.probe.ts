import { expect, it } from "vitest";
import * as timers from "node:timers";

it("schedules a throw after the last test", () => {
  timers.setTimeout(() => {
    throw new Error("late timer probe");
  }, 50);
  expect(true).toBe(true);
});
