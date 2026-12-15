import { expect, it } from "vitest";
import { setInterval as every } from "node:timers/promises";

it("leaves an interval iterator unfinished", async () => {
  const iterator = every(10);
  await iterator.next();
  expect(true).toBe(true);
});
