import ts from "typescript-eslint";
import js from "@eslint/js";
import svelte from "eslint-plugin-svelte";
import globals from "globals";

export default [
  { ignores: ["**/node_modules/**", "**/dist/**", "site/**"] },
  js.configs.recommended,
  ...ts.configs.recommended,
  ...svelte.configs["flat/recommended"],
  {
    files: ["apps/web/**/*.{ts,svelte}", "packages/ts-client/**/*.ts"],
    languageOptions: { globals: { ...globals.browser, ...globals.node } },
  },
  {
    // The externalized dependency fixture of the timer probes (issue #59):
    // plain runtime modules, one of them CommonJS on purpose.
    files: ["apps/web/test/timer-probes/external/*.{mjs,cjs}"],
    languageOptions: { globals: globals.node },
  },
  {
    files: ["apps/web/test/timer-probes/external/*.cjs"],
    languageOptions: { sourceType: "commonjs" },
    rules: { "@typescript-eslint/no-require-imports": "off" },
  },
  {
    files: ["**/*.svelte", "**/*.svelte.ts"],
    languageOptions: { parserOptions: { parser: ts.parser } },
  },
];
