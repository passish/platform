import { expect, it } from "vitest";

// A chain of immediates outlasts the worker's teardown without any delay. It
// is deterministic: the throw happens on the last hop.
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
