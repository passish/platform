import { expect, it } from "vitest";
import { setTimeout as later } from "node:timers";

it("starts a timeout again after it ran, and it throws after the last test", async () => {
  let runs = 0;
  const timeout = later(() => {
    runs += 1;
    if (runs === 2) throw new Error("late refresh probe");
  }, 20);
  await new Promise((resolve) => setTimeout(resolve, 40));
  expect(runs).toBe(1);
  timeout.refresh();
});
