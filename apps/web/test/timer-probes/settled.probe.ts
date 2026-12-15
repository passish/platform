import { expect, it } from "vitest";

it("schedules timers that complete after the last test", () => {
  let runs = 0;
  const interval = setInterval(() => {
    runs += 1;
    if (runs === 3) {
      clearInterval(interval);
      setTimeout(() => {
        if (runs !== 3) throw new Error(`interval ran ${runs} times`);
      }, 20);
    }
  }, 10);
  setTimeout(() => undefined, 100);
  expect(runs).toBe(0);
});
