// Runs the timer probes in this folder through the web Vitest configuration
// and checks each outcome (issues #39, #55 and #59). The probes end in
// `.probe.ts`, so the normal test run never collects them. Run with
// `bun run test:timer-probes` from apps/web; the command exits nonzero if any
// probe has an unexpected result.
//
// With `--draining-forks`, the probes run through the experimental pool of
// issue #60 instead, and each probe's `drained` expectations apply.
import { fileURLToPath } from "node:url";
import { createVitest } from "vitest/node";
import { drainingForks, leakMessage } from "../fork-drain/pool";

interface Probe {
  files: string[];
  /** Expected messages of the unhandled errors, one error each, if any. */
  unhandled?: string[];
  /** File the unhandled error must be attributed to. */
  origin?: string;
  /** Files that must fail, for example through a hook timeout. */
  failed?: string[];
  /** A documented gap: the probe records that a late throw is still lost. */
  gap?: boolean;
  /** Values for `inject` in the probe file. */
  provide?: Record<string, string>;
  /** Expectations that replace the above with `--draining-forks` (#60). */
  drained?: Pick<Probe, "unhandled" | "origin" | "failed">;
}

const draining = process.argv.includes("--draining-forks");
// Also the hook timeout below: longer than every timer the probes schedule.
const bound = 2_000;

const promiseForms = [
  "then",
  "await",
  "1 s",
  "namespace",
  "default",
  "unprefixed",
  "unprefixed default",
  "timers.promises",
  "default timers.promises",
  "immediate chain",
  "interval",
  "scheduler.wait",
  "scheduler.yield chain",
];

const requireForms = [
  "node:timers",
  "timers",
  "node:timers/promises",
  "timers/promises",
];

const probes: Record<string, Probe> = {
  "0 ms timer throws after the last test": {
    files: ["late-0ms"],
    unhandled: ["late timer probe"],
  },
  "50 ms timer throws after the last test": {
    files: ["late-50ms"],
    unhandled: ["late timer probe"],
  },
  "1 s timer throws after the last test": {
    files: ["late-1s"],
    unhandled: ["late timer probe"],
  },
  "timer throws during the following test": {
    files: ["following-test"],
    unhandled: ["late timer probe"],
  },
  "timers complete after the last test": { files: ["settled"] },
  "cancelled timers": { files: ["cancelled"] },
  "leaked interval fails through the hook timeout": {
    files: ["leaked-interval"],
    failed: ["leaked-interval"],
    // Behavior change: the hook timeout, then the leak.
    drained: {
      failed: ["leaked-interval"],
      unhandled: [leakMessage(bound)],
      origin: "leaked-interval",
    },
  },
  "late throw is attributed to its own file": {
    files: ["late-50ms", "settled", "cancelled"],
    unhandled: ["late timer probe"],
    origin: "late-50ms",
  },
  "imported named timer throws after the last test": {
    files: ["imported-named"],
    unhandled: ["late timer probe"],
  },
  "imported namespace timer throws after the last test": {
    files: ["imported-namespace"],
    unhandled: ["late timer probe"],
  },
  "imported default timer throws after the last test": {
    files: ["imported-default"],
    unhandled: ["late timer probe"],
  },
  "timer imported without node: throws after the last test": {
    files: ["imported-unprefixed"],
    unhandled: ["late timer probe"],
  },
  "default imported without node: throws after the last test": {
    files: ["imported-unprefixed-default"],
    unhandled: ["late timer probe"],
  },
  "imported 1 s timer throws after the last test": {
    files: ["imported-1s"],
    unhandled: ["late timer probe"],
  },
  "imported interval throws after the last test": {
    files: ["imported-interval"],
    unhandled: ["late interval probe"],
  },
  "global immediate chain throws after the last test": {
    files: ["immediate-global"],
    unhandled: ["late immediate probe"],
  },
  "imported immediate chain throws after the last test": {
    files: ["immediate-imported"],
    unhandled: ["late immediate probe"],
  },
  "imported and global timers cancel, pass through and settle": {
    files: ["imported-settled"],
  },
  "leaked imported interval fails through the hook timeout": {
    files: ["leaked-imported-interval"],
    failed: ["leaked-imported-interval"],
    // Behavior change: the hook timeout, then the leak.
    drained: {
      failed: ["leaked-imported-interval"],
      unhandled: [leakMessage(bound)],
      origin: "leaked-imported-interval",
    },
  },
  "imported late throw is attributed to its own file": {
    files: ["imported-named", "imported-settled", "settled"],
    unhandled: ["late timer probe"],
    origin: "imported-named",
  },
  "long timers cancelled through close, Symbol.dispose and using": {
    files: ["cancelled-handles"],
  },
  "timeout started again with refresh throws after the last test": {
    files: ["refresh-late"],
    unhandled: ["late refresh probe"],
  },
  "timeout refreshed in its own callback throws after the last test": {
    files: ["refresh-in-callback"],
    unhandled: ["late refresh probe"],
  },
  ...Object.fromEntries(
    promiseForms.map((form) => [
      `promise timer (${form}) throws after the last test`,
      {
        files: ["promise-forms"],
        unhandled: ["late promise probe"],
        provide: { promiseForm: form },
      },
    ]),
  ),
  "promise timers pass values, abort, iterate and settle": {
    files: ["promise-settled"],
  },
  "unhandled abort of a promise timer is still reported": {
    files: ["promise-abort-unhandled"],
    unhandled: ["The operation was aborted"],
  },
  "leaked promise interval iterator fails through the hook timeout": {
    files: ["leaked-promise-interval"],
    failed: ["leaked-promise-interval"],
    // Behavior change: the hook timeout, then the leak.
    drained: {
      failed: ["leaked-promise-interval"],
      unhandled: [leakMessage(bound)],
      origin: "leaked-promise-interval",
    },
  },
  "promise late throw is attributed to its own file": {
    files: ["promise-forms", "promise-settled", "settled"],
    unhandled: ["late promise probe"],
    origin: "promise-forms",
    provide: { promiseForm: "then" },
  },
  "required timers module throw after the last test is lost": {
    files: ["unsupported-require"],
    gap: true,
    drained: { unhandled: ["late require probe"] },
  },
  // Issue #59: modules that the runtime loads directly. In the default pool
  // these record the gap exactly: the late throw is lost and the file passes.
  ...Object.fromEntries(
    requireForms.map((form) => [
      `createRequire("${form}") timer throw after the last test is lost`,
      {
        files: ["require-forms"],
        gap: true,
        provide: { requireForm: form },
        drained: { unhandled: ["late require probe"] },
      },
    ]),
  ),
  ...Object.fromEntries(
    ["esm", "cjs"].map((format) => [
      `externalized ${format} dependency's timers module throw is lost`,
      {
        files: ["external"],
        gap: true,
        provide: { externalForm: `${format} module` },
        drained: { unhandled: ["late external probe"] },
      },
    ]),
  ),
  ...Object.fromEntries(
    ["esm", "cjs"].map((format) => [
      `externalized ${format} dependency's global timer throws after the last test`,
      {
        files: ["external"],
        unhandled: ["late external probe"],
        provide: { externalForm: `${format} global` },
      },
    ]),
  ),
  "leaked required interval is lost": {
    files: ["leaked-required-interval"],
    gap: true,
    drained: {
      unhandled: [leakMessage(bound)],
      origin: "leaked-required-interval",
    },
  },
  "runtime-loaded timers settle and cancel": { files: ["runtime-settled"] },
  "required late throw is attributed to its own file": {
    files: ["require-forms", "runtime-settled", "settled"],
    gap: true,
    provide: { requireForm: "node:timers" },
    drained: { unhandled: ["late require probe"], origin: "require-forms" },
  },
};

const here = fileURLToPath(new URL(".", import.meta.url));
const root = fileURLToPath(new URL("../..", import.meta.url));
const path = (name: string) => `${here}${name}.probe.ts`;

function describeError(error: unknown) {
  const { message, VITEST_TEST_PATH } = (error ?? {}) as {
    message?: string;
    VITEST_TEST_PATH?: string;
  };
  return { message, origin: VITEST_TEST_PATH };
}

let failures = 0;
const total = performance.now();
for (const [name, defaults] of Object.entries(probes)) {
  const probe = draining ? { ...defaults, ...defaults.drained } : defaults;
  const started = performance.now();
  const vitest = await createVitest({
    root,
    include: probe.files.map(path),
    watch: false,
    reporters: [{}],
    // A short hook timeout keeps the leaked-interval probe quick; it is still
    // longer than every timer the other probes schedule.
    hookTimeout: bound,
    provide: probe.provide,
    ...(draining && { pool: drainingForks({ drainTimeout: bound }) }),
  });
  let problems: string[];
  try {
    const result = await vitest.start();
    const errors = result.unhandledErrors.map(describeError);
    const failed = result.testModules
      .filter((module) => module.state() === "failed")
      .map((module) => module.moduleId);
    const expectedFailed = (probe.failed ?? []).map(path);
    problems = [
      ...(errors
        .map((error) => error.message ?? "")
        .sort()
        .join("\n") === [...(probe.unhandled ?? [])].sort().join("\n")
        ? []
        : [
            `expected errors: ${(probe.unhandled ?? []).join(", ") || "none"}`,
            `got errors: ${errors.map((error) => error.message).join(", ") || "none"}`,
          ]),
      ...(probe.origin &&
      errors.some((error) => error.origin !== path(probe.origin as string))
        ? [`errors attributed to ${errors.map((e) => e.origin).join(", ")}`]
        : []),
      ...(failed.sort().join() === expectedFailed.sort().join()
        ? []
        : [`failed files: ${failed.join(", ") || "none"}`]),
      ...(result.testModules.length === probe.files.length
        ? []
        : [`ran ${result.testModules.length} of ${probe.files.length} files`]),
    ];
  } finally {
    await vitest.close();
  }
  const seconds = ((performance.now() - started) / 1000).toFixed(1);
  failures += problems.length ? 1 : 0;
  console.log(
    `${problems.length ? "FAIL" : "ok  "} ${name}` +
      `${probe.gap && !draining ? " [known gap]" : ""} (${seconds} s)` +
      problems.map((problem) => `\n     ${problem}`).join(""),
  );
}
console.log(
  `${Object.keys(probes).length} probes, ${failures} failed` +
    `${draining ? " (draining forks)" : ""}, ` +
    `${((performance.now() - total) / 1000).toFixed(1)} s`,
);
process.exitCode = failures ? 1 : 0;
