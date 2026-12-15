import { expect, it } from "vitest";

it("schedules a throw after the last test", () => {
  setTimeout(() => {
    throw new Error("late timer probe");
  }, 0);
  expect(true).toBe(true);
});
