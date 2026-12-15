// The CommonJS form of late-timer.mjs. Vitest externalizes it too, and the
// runtime's own `require` gives it the timers module (issue #59).
"use strict";
const timers = require("node:timers");

module.exports = {
  /** Whether the runtime's CommonJS loader holds this module. */
  inRequireCache: require.cache[__filename] !== undefined,
  moduleSetTimeout: timers.setTimeout,
  /**
   * @param {() => void} callback
   * @param {number} delay
   */
  throughModule: (callback, delay) => timers.setTimeout(callback, delay),
  /**
   * @param {() => void} callback
   * @param {number} delay
   */
  throughGlobal: (callback, delay) => setTimeout(callback, delay),
};
