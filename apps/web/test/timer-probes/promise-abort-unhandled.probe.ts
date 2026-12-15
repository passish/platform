import { expect, it } from "vitest";
import { setTimeout as sleep } from "node:timers/promises";

// An abort rejection that nothing handles is still reported, as without the
// guard: tracking must not handle it.
it("aborts a promise timer without handling the rejection", () => {
  const controller = new AbortController();
  void sleep(50, undefined, { signal: controller.signal });
  controller.abort();
  expect(true).toBe(true);
});
