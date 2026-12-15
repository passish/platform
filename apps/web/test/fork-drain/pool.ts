// Experimental pool for issue #60, not used by default runs or CI. It is
// Vitest's `forks` pool with its own fork entry (worker.ts), which lets each
// test file's event loop empty before the file is reported as finished. A
// timer that the setup file cannot track, such as one from a module that the
// runtime loads directly (issue #59), then still runs, and a late throw from
// it is reported with its file.
//
// Built on Vitest's experimental `PoolRunnerInitializer` and `ForksPoolWorker`
// API and the public `vitest/worker` entry.
import { fileURLToPath } from "node:url";
import {
  ForksPoolWorker,
  type PoolOptions,
  type PoolRunnerInitializer,
} from "vitest/node";

export { leakMessage } from "./leak.ts";

export interface DrainingForksOptions {
  /** Milliseconds a file's event loop may take to empty after its last test. */
  drainTimeout?: number;
}

const entry = fileURLToPath(new URL("./worker.ts", import.meta.url));

class DrainingForksWorker extends ForksPoolWorker {
  override readonly name = "draining-forks";
  protected override readonly entrypoint = entry;

  constructor(options: PoolOptions, drainTimeout: number) {
    super(options);
    this.env = { ...this.env, PASSISH_DRAIN_TIMEOUT: String(drainTimeout) };
  }
}

export function drainingForks({
  drainTimeout = 5_000,
}: DrainingForksOptions = {}): PoolRunnerInitializer {
  return {
    name: "draining-forks",
    createPoolWorker: (options) =>
      new DrainingForksWorker(options, drainTimeout),
  };
}
