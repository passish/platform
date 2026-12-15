import { expect, it } from "vitest";
import { clearInterval, setInterval } from "node:timers";

it("schedules an interval that throws after the last test", () => {
  let runs = 0;
  const interval = setInterval(() => {
    runs += 1;
    if (runs === 3) {
      clearInterval(interval);
      throw new Error("late interval probe");
    }
  }, 20);
  expect(runs).toBe(0);
});
