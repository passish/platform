import { afterEach, expect, it, vi } from "vitest";
import {
  clearImmediate as cancelImmediate,
  clearInterval as cancelInterval,
  clearTimeout as cancelTimeout,
  setImmediate as soon,
  setInterval as every,
  setTimeout as later,
} from "node:timers";

const fail = () => {
  throw new Error("cancelled timer probe");
};

afterEach(() => {
  vi.useRealTimers();
});

it("clears imported and global timers through either clear function", () => {
  clearTimeout(later(fail, 50));
  cancelTimeout(setTimeout(fail, 50));
  clearInterval(every(fail, 10));
  cancelInterval(setInterval(fail, 10));
  clearImmediate(soon(fail));
  cancelImmediate(setImmediate(fail));
  clearTimeout(Number(later(fail, 50)));
  cancelTimeout(later(fail, 3_600_000));
  expect(true).toBe(true);
});

it("passes handles and callback arguments through", async () => {
  const handle = later(() => undefined, 0);
  expect(typeof handle.refresh).toBe("function");
  const values = await new Promise((resolve) => {
    later((a: string) => soon((b: string) => resolve([a, b]), "b"), 0, "a");
  });
  expect(values).toEqual(["a", "b"]);
});

it("keeps fake timers on the global functions only", () => {
  vi.useFakeTimers();
  const runs: string[] = [];
  setTimeout(() => runs.push("global"), 100);
  later(() => runs.push("imported"), 20);
  // A fake timer that never fires must not keep the file waiting.
  setTimeout(fail, 10_000);
  vi.advanceTimersByTime(100);
  expect(runs).toEqual(["global"]);
});

it("schedules nested timers that complete after the last test", () => {
  let runs = 0;
  const interval = every(() => {
    runs += 1;
    if (runs === 3) {
      cancelInterval(interval);
      setTimeout(() => soon(() => later(() => undefined, 20)), 10);
    }
  }, 10);
  expect(runs).toBe(0);
});
