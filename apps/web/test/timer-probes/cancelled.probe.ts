import { expect, it } from "vitest";

it("cancels its timers", () => {
  const timeout = setTimeout(() => {
    throw new Error("cancelled timer probe");
  }, 50);
  const long = setTimeout(() => undefined, 3_600_000);
  const interval = setInterval(() => undefined, 10);
  clearTimeout(timeout);
  clearTimeout(long);
  clearInterval(interval);
  expect(true).toBe(true);
});
