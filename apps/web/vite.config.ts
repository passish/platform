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
  },
}));
