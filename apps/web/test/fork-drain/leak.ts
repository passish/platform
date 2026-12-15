/** The message of the error for a file whose event loop did not empty (#60). */
export function leakMessage(drainTimeout: number) {
  return (
    `Test file did not let its worker exit within ${drainTimeout} ms ` +
    "after its last test: a timer or other handle is still pending"
  );
}
