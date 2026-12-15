import { afterEach, expect, it, vi } from "vitest";
import {
  setImmediate as soon,
  setInterval as every,
  scheduler,
  setTimeout as sleep,
} from "node:timers/promises";

afterEach(() => {
  vi.useRealTimers();
});

it("passes values through", async () => {
  expect(await sleep(5, "timeout")).toBe("timeout");
  expect(await soon("immediate")).toBe("immediate");
  expect(await scheduler.wait(5)).toBeUndefined();
  expect(await scheduler.yield()).toBeUndefined();
});

it("rejects aborted timers with the original error, which can be handled", async () => {
  const controller = new AbortController();
  const timeout = sleep(3_600_000, "never", { signal: controller.signal });
  const immediate = soon("never", { signal: controller.signal });
  controller.abort();
  await expect(timeout).rejects.toMatchObject({ name: "AbortError" });
  await expect(immediate).rejects.toMatchObject({ name: "AbortError" });
});

it("iterates an interval lazily and stops on break, return and abort", async () => {
  let ticks = 0;
  for await (const value of every(5, "tick")) {
    expect(value).toBe("tick");
    if (++ticks === 3) break;
  }
  const iterator = every(5, "once");
  expect(await iterator.next()).toEqual({ done: false, value: "once" });
  await iterator.return?.();
  const controller = new AbortController();
  const aborted = every(5, "x", { signal: controller.signal });
  await aborted.next();
  controller.abort();
  await expect(aborted.next()).rejects.toMatchObject({ name: "AbortError" });
});

it("keeps fake timers on the global functions only", async () => {
  vi.useFakeTimers();
  expect(await sleep(5, "real")).toBe("real");
});

it("schedules nested promise timers that complete after the last test", () => {
  void sleep(10)
    .then(() => soon())
    .then(() => scheduler.wait(10))
    .then(() => sleep(20, "done"));
  expect(true).toBe(true);
});
