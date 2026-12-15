/**
 * Remembers the element last focused inside a region, so that focus removed
 * together with its content can be put back without ever taking focus from
 * something else (#74). Wire `focusin` and `focusout` on the region's element.
 */
export class FocusMemory {
  private last: Element | null = null;

  focusin = (event: FocusEvent) => {
    this.last = event.target instanceof Element ? event.target : null;
  };
  /** Focus moved to another element outside the region: nothing to restore. */
  focusout = (event: FocusEvent) => {
    const next = event.relatedTarget,
      region = event.currentTarget;
    if (
      next instanceof Node &&
      region instanceof Node &&
      !region.contains(next)
    )
      this.last = null;
  };
  /**
   * Whether focus was lost with removed content: the element last focused in the
   * region is no longer in the document and nothing else holds focus now. Focus
   * the user has since moved to another element is kept.
   */
  get lost() {
    const active = document.activeElement;
    return (
      this.last !== null &&
      !this.last.isConnected &&
      (active === null ||
        active === document.body ||
        active === document.documentElement ||
        !active.isConnected)
    );
  }
  /** Focus the first available target, only if focus was lost with removed content. */
  restore(...targets: (HTMLElement | null | undefined)[]) {
    const target = targets.find((item) => item?.isConnected);
    if (!this.lost || !target) return false;
    target.focus();
    return true;
  }
}
