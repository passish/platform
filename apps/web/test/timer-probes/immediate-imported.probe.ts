import { expect, it } from "vitest";
import { setImmediate } from "node:timers";

it("schedules a chain of immediates that throws after the last test", () => {
  let hops = 0;
  const hop = () => {
    hops += 1;
    if (hops === 20_000) throw new Error("late immediate probe");
    setImmediate(hop);
  };
  setImmediate(hop);
  expect(hops).toBe(0);
});
