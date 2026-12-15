// A test dependency that Vitest externalizes (`test.server.deps.external` in
// vite.config.ts), so the runtime loads it directly, without Vitest's transform
// or module mocks (issue #59). `moduleSetTimeout` lets a probe check that.
import { setTimeout as moduleSetTimeout } from "node:timers";

export { moduleSetTimeout };

/**
 * @param {() => void} callback
 * @param {number} delay
 */
export function throughModule(callback, delay) {
  return moduleSetTimeout(callback, delay);
}

/**
 * @param {() => void} callback
 * @param {number} delay
 */
export function throughGlobal(callback, delay) {
  return setTimeout(callback, delay);
}
