import { expect, it } from "vitest";

it("schedules a throw", () => {
  setTimeout(() => {
    throw new Error("late timer probe");
  }, 5);
  expect(true).toBe(true);
});

it("is still running when the timer fires", async () => {
  await new Promise((resolve) => setTimeout(resolve, 30));
});
