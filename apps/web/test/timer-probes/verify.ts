// Runs the timer probes in this folder through the web Vitest configuration
// and checks each outcome (issue #39). The probes end in `.probe.ts`, so the
// normal test run never collects them. Run with `bun run test:timer-probes`
// from apps/web; the command exits nonzero if any probe has an unexpected result.
import { fileURLToPath } from "node:url";
import { createVitest } from "vitest/node";

interface Probe {
  files: string[];
  /** Expected message of the one unhandled error, if any. */
  unhandled?: string;
  /** File the unhandled error must be attributed to. */
  origin?: string;
  /** Files that must fail, for example through a hook timeout. */
  failed?: string[];
}

const probes: Record<string, Probe> = {
  "0 ms timer throws after the last test": {
    files: ["late-0ms"],
    unhandled: "late timer probe",
  },
  "50 ms timer throws after the last test": {
    files: ["late-50ms"],
    unhandled: "late timer probe",
  },
  "1 s timer throws after the last test": {
    files: ["late-1s"],
    unhandled: "late timer probe",
  },
  "timer throws during the following test": {
    files: ["following-test"],
    unhandled: "late timer probe",
  },
  "timers complete after the last test": { files: ["settled"] },
  "cancelled timers": { files: ["cancelled"] },
  "leaked interval fails through the hook timeout": {
    files: ["leaked-interval"],
    failed: ["leaked-interval"],
  },
  "late throw is attributed to its own file": {
    files: ["late-50ms", "settled", "cancelled"],
    unhandled: "late timer probe",
    origin: "late-50ms",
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
for (const [name, probe] of Object.entries(probes)) {
  const started = performance.now();
  const vitest = await createVitest({
    root,
    include: probe.files.map(path),
    watch: false,
    reporters: [{}],
    // A short hook timeout keeps the leaked-interval probe quick; it is still
    // longer than every timer the other probes schedule.
    hookTimeout: 2_000,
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
      ...(probe.unhandled
        ? errors.length === 1 && errors[0].message === probe.unhandled
          ? []
          : [`expected one "${probe.unhandled}" error, got ${errors.length}`]
        : errors.map((error) => `unexpected error "${error.message}"`)),
      ...(probe.origin && errors[0]?.origin !== path(probe.origin)
        ? [`error attributed to ${errors[0]?.origin}`]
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
    `${problems.length ? "FAIL" : "ok  "} ${name} (${seconds} s)` +
      problems.map((problem) => `\n     ${problem}`).join(""),
  );
}
process.exitCode = failures ? 1 : 0;
