// Entry of a draining fork (issue #60). It runs Vitest's worker through the
// public `vitest/worker` API, as Vitest's own fork entry does, with one
// difference: after the tests of its file, and before it reports the file as
// finished, it waits until the event loop is empty. Its IPC channel is
// unreferenced meanwhile, so only what the tests left behind keeps the loop
// busy, such as a timer from a module the runtime loaded directly (issue #59).
// A late throw from such a timer is then reported by Vitest, with its file,
// like any unhandled error during the run. A file whose loop does not empty
// within the bound fails with a leak error. Node process APIs are used
// because this is test tooling that runs in a child process.
import { init, runBaseTests, setupEnvironment } from "vitest/worker";
import { leakMessage } from "./leak.ts";

type State = Parameters<typeof runBaseTests>[1];

// Taken before the setup file wraps the global timers, so the bound is not
// tracked by the late timer guard.
const nativeSetTimeout = globalThis.setTimeout;
const nativeClearTimeout = globalThis.clearTimeout;
const exit = process.exit.bind(process);
const bound = Number(process.env.PASSISH_DRAIN_TIMEOUT ?? 5_000);

function send(message: unknown) {
  if (!process.send) throw new Error("draining-forks: no IPC channel");
  process.send(message);
}

// As in Vitest's fork entry: without a parent, nobody receives results.
const onDisconnect = () => exit(1);
const onError = (error: { code?: string }) => {
  if (error?.code === "ERR_IPC_CHANNEL_CLOSED" || error?.code === "EPIPE") {
    exit(1);
  }
};
process.on("disconnect", onDisconnect);
process.on("error", onError);

// Resolves once the event loop is empty, or rejects after the bound.
function drained(): Promise<void> {
  return new Promise<void>((resolve, reject) => {
    const timer = nativeSetTimeout(
      () => reject(new Error(leakMessage(bound))),
      bound,
    ) as unknown as { unref(): void };
    timer.unref();
    process.once("beforeExit", () => {
      nativeClearTimeout(timer as never);
      resolve();
    });
    process.channel?.unref();
  }).finally(() => process.channel?.ref());
}

async function run(state: State, traces: Parameters<typeof runBaseTests>[2]) {
  if (state.config.isolate === false || state.ctx.files.length !== 1) {
    throw new Error("draining-forks runs exactly one test file per fork");
  }
  await runBaseTests("run", state, traces);
  await drained().catch((error: unknown) => {
    // Attributed to the file, as Vitest does for unhandled errors.
    throw Object.assign(error as Error, {
      VITEST_TEST_PATH: state.ctx.files[0].filepath,
    });
  });
}

init({
  post: send,
  on: (callback) => void process.on("message", callback),
  off: (callback) => void process.off("message", callback),
  runTests: run,
  collectTests: (state, traces) => runBaseTests("collect", state, traces),
  setup: setupEnvironment,
  teardown: () => {
    process.removeAllListeners("message");
    process.off("disconnect", onDisconnect);
    process.off("error", onError);
    process.exit = exit;
  },
});
