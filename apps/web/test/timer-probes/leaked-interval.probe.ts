import { expect, it } from "vitest";

it("leaves an interval running", () => {
  setInterval(() => undefined, 10);
  expect(true).toBe(true);
});
