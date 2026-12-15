import { expect, it } from "vitest";
import { setTimeout as sleep } from "node:timers/promises";

// Known gap: timers/promises is not tracked, so this late throw is lost.
it("schedules a throw through timers/promises after the last test", () => {
  void sleep(50).then(() => {
    throw new Error("late promises probe");
  });
  expect(true).toBe(true);
});
