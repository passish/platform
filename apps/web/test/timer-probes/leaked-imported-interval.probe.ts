import { expect, it } from "vitest";
import { setInterval } from "node:timers";

it("leaves an imported interval running", () => {
  setInterval(() => undefined, 10);
  expect(true).toBe(true);
});
