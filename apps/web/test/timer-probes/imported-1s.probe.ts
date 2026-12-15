import { expect, it } from "vitest";
import { setTimeout as later } from "node:timers";

it("schedules a throw after the last test", () => {
  later(() => {
    throw new Error("late timer probe");
  }, 1000);
  expect(true).toBe(true);
});
