import { expect, inject, it } from "vitest";
import * as namespace from "node:timers/promises";
import {
  setImmediate as soon,
  setInterval as every,
  scheduler,
  setTimeout as sleep,
} from "node:timers/promises";
import defaultPromises from "node:timers/promises";
import { setTimeout as unprefixed } from "timers/promises";
import unprefixedDefault from "timers/promises";
import timers, { promises } from "node:timers";

declare module "vitest" {
  export interface ProvidedContext {
    promiseForm: string;
  }
}

const fail = () => {
  throw new Error("late promise probe");
};

// Each form schedules one throw after the last test. The verifier runs this
// file once per form, so another tracked timer cannot hide a missed one.
const forms: Record<string, () => void> = {
  then: () => void sleep(50).then(fail),
  await: () =>
    void (async () => {
      await sleep(50);
      fail();
    })(),
  "1 s": () => void sleep(1000).then(fail),
  namespace: () => void namespace.setTimeout(50).then(fail),
  default: () => void defaultPromises.setTimeout(50).then(fail),
  unprefixed: () => void unprefixed(50).then(fail),
  "unprefixed default": () => void unprefixedDefault.setTimeout(50).then(fail),
  "timers.promises": () => void promises.setTimeout(50).then(fail),
  "default timers.promises": () =>
    void timers.promises.setTimeout(50).then(fail),
  "immediate chain": () =>
    void (async () => {
      for (let hop = 0; hop < 20_000; hop += 1) await soon();
      fail();
    })(),
  interval: () =>
    void (async () => {
      let ticks = 0;
      for await (const tick of every(20)) {
        ticks += 1;
        if (ticks === 3) fail();
        expect(tick).toBeUndefined();
      }
    })(),
  "scheduler.wait": () => void scheduler.wait(50).then(fail),
  "scheduler.yield chain": () =>
    void (async () => {
      for (let hop = 0; hop < 20_000; hop += 1) await scheduler.yield();
      fail();
    })(),
};

it("schedules a promise timer that throws after the last test", () => {
  const form = forms[inject("promiseForm")];
  expect(form).toBeTypeOf("function");
  form();
});
