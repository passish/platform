import { createRequire } from "node:module";
import { expect, it } from "vitest";
import * as esm from "./external/late-timer.mjs";
import cjs from "./external/late-timer.cjs";

type Timers = typeof import("node:timers");
type PromiseTimers = typeof import("node:timers/promises");

const require = createRequire(import.meta.url);
const timers = require("node:timers") as Timers;
const promises = require("node:timers/promises") as PromiseTimers;

// Issue #59 control: runtime-loaded timers that complete or are cancelled
// after the last test cause no error and leave nothing pending.
it("schedules runtime-loaded timers that settle after the last test", async () => {
  const seen: string[] = [];
  timers.setTimeout(() => seen.push("timeout"), 20);
  let runs = 0;
  const interval = timers.setInterval(() => {
    runs += 1;
    if (runs === 3) timers.clearInterval(interval);
  }, 5);
  timers.clearTimeout(timers.setTimeout(() => undefined, 3_600_000));
  timers.setTimeout(() => undefined, 3_600_000).close();
  timers.clearImmediate(timers.setImmediate(() => undefined));
  const controller = new AbortController();
  promises
    .setTimeout(3_600_000, undefined, { signal: controller.signal })
    .catch((error: unknown) => seen.push((error as Error).name));
  controller.abort();
  esm.throughModule(() => seen.push("esm"), 20);
  cjs.throughModule(() => seen.push("cjs"), 20);
  expect(await promises.setTimeout(1, "value")).toBe("value");
});
