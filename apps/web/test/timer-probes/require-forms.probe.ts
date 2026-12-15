import { createRequire } from "node:module";
import { expect, inject, it } from "vitest";
import * as mockedTimers from "node:timers";
import * as mockedPromises from "node:timers/promises";

declare module "vitest" {
  export interface ProvidedContext {
    requireForm: string;
  }
}

type Required = { setTimeout: (...args: unknown[]) => unknown };

const fail = () => {
  throw new Error("late require probe");
};

// Issue #59. The verifier runs this file once per specifier: `node:timers`,
// `timers`, `node:timers/promises` and `timers/promises`.
it("schedules a throw through a required timers module after the last test", () => {
  const form = inject("requireForm");
  const required = createRequire(import.meta.url)(form) as Required;
  const promises = form.endsWith("/promises");
  // The runtime's own module, not the setup file's mock.
  expect(required.setTimeout).not.toBe(
    promises ? mockedPromises.setTimeout : mockedTimers.setTimeout,
  );
  if (promises) void (required.setTimeout(50) as Promise<void>).then(fail);
  else required.setTimeout(fail, 50);
});
