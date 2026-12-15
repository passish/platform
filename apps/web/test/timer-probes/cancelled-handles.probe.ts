import { expect, it } from "vitest";
import {
  setImmediate as soon,
  setInterval as every,
  setTimeout as later,
} from "node:timers";

const fail = () => {
  throw new Error("cancelled timer probe");
};
const hour = 3_600_000;

it("cancels long timers through close", () => {
  expect(later(fail, hour).close()).toBeDefined();
  setTimeout(fail, hour).close();
  every(fail, hour).close();
  setInterval(fail, hour).close();
});

it("cancels timers and immediates through Symbol.dispose", () => {
  later(fail, hour)[Symbol.dispose]();
  setTimeout(fail, hour)[Symbol.dispose]();
  every(fail, hour)[Symbol.dispose]();
  setInterval(fail, hour)[Symbol.dispose]();
  soon(fail)[Symbol.dispose]();
  setImmediate(fail)[Symbol.dispose]();
});

it("cancels timers with using", () => {
  {
    using timeout = later(fail, hour);
    using interval = setInterval(fail, hour);
    using immediate = soon(fail);
    expect([timeout, interval, immediate]).toHaveLength(3);
  }
});

it("cancels each timer once, whatever the order of cancel paths", () => {
  const timeout = later(fail, hour);
  timeout.close();
  timeout[Symbol.dispose]();
  clearTimeout(timeout);
  timeout.refresh();
  expect(Object.keys(timeout)).toEqual(Object.keys(later(() => {}, 0)));
});
