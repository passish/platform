import { expect, it } from "vitest";

it("schedules a timeout that refreshes itself and throws on its second run", () => {
  let runs = 0;
  const timeout = setTimeout(() => {
    runs += 1;
    if (runs === 1) timeout.refresh();
    else throw new Error("late refresh probe");
  }, 20);
  expect(runs).toBe(0);
});
