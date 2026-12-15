import { defineConfig } from "vitest/config";
import { svelte } from "@sveltejs/vite-plugin-svelte";
import tailwindcss from "@tailwindcss/vite";
import { loadEnv } from "vite";
export default defineConfig(({ mode }) => ({
  server: {
    proxy: {
      "/api/v1":
        loadEnv(mode, ".", "PASSISH_").PASSISH_API_PROXY ??
        "http://127.0.0.1:8000",
    },
  },
  plugins: [tailwindcss(), svelte()],
  resolve: { conditions: ["browser"] },
  test: {
    environment: "happy-dom",
    setupFiles: ["./test/setup.ts"],
    // The timer probes' fixture stands in for an externalized dependency: the
    // runtime loads it without Vitest's transform or mocks (issue #59).
    server: { deps: { external: [/\/test\/timer-probes\/external\//] } },
  },
}));
