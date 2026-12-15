import { expect, inject, it } from "vitest";
import { setTimeout as mocked } from "node:timers";
import * as esm from "./external/late-timer.mjs";
import cjs from "./external/late-timer.cjs";

declare module "vitest" {
  export interface ProvidedContext {
    externalForm: string;
  }
}

const fail = () => {
  throw new Error("late external probe");
};

// Issue #59. The verifier runs this file once per form.
const forms: Record<string, () => unknown> = {
  "esm module": () => esm.throughModule(fail, 50),
  "cjs module": () => cjs.throughModule(fail, 50),
  "esm global": () => esm.throughGlobal(fail, 50),
  "cjs global": () => cjs.throughGlobal(fail, 50),
};

it("schedules a throw from an externalized dependency after the last test", () => {
  // The fixture was loaded by the runtime, not by Vitest: the setup file's
  // timers mock, which applies to every module Vitest loads, did not reach it.
  expect(esm.moduleSetTimeout).not.toBe(mocked);
  expect(cjs.moduleSetTimeout).not.toBe(mocked);
  expect(cjs.inRequireCache).toBe(true);
  forms[inject("externalForm")]();
});
