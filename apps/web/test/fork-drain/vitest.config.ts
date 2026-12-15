// Opt-in configuration for the draining-forks experiment (issue #60). Run
// with `bun run test:draining-forks` in apps/web. Default runs and CI do not
// use it.
import { fileURLToPath } from "node:url";
import { defineConfig, mergeConfig, type ViteUserConfig } from "vitest/config";
import base from "../../vite.config.ts";
import { drainingForks } from "./pool.ts";

export default defineConfig((env) =>
  mergeConfig(
    (typeof base === "function" ? base(env) : base) as ViteUserConfig,
    {
      root: fileURLToPath(new URL("../..", import.meta.url)),
      test: { pool: drainingForks() },
    },
  ),
);
