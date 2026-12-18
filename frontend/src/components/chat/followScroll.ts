/**
 * Coalesces "follow the latest content" scroll writes into at most one write
 * per animation frame.
 *
 * Streaming used to run two writers against the same position on every token:
 * the transcript effect called `container.scrollTo({ behavior: "smooth" })`
 * while the ResizeObserver wrote `container.scrollTop` directly. Over one
 * frame both target the same bottom offset, retargeting the smooth animation
 * and making the viewport jitter. This helper keeps a single scheduler; the
 * actual write reads `scrollHeight` once and mutates `scrollTop` once.
 *
 * `isAllowed` is re-checked inside the frame, so a user who scrolls up before
 * the frame runs is not pulled back down.
 */
export interface FollowScrollWriter {
  schedule: () => void;
  cancel: () => void;
  dispose: () => void;
}

export function createFollowScrollWriter(
  write: () => void,
  isAllowed: () => boolean = () => true,
): FollowScrollWriter {
  let frame: number | null = null;
  let disposed = false;

  return {
    schedule() {
      if (disposed || frame !== null) return;
      frame = requestAnimationFrame(() => {
        frame = null;
        if (disposed || !isAllowed()) return;
        write();
      });
    },
    cancel() {
      if (frame === null) return;
      cancelAnimationFrame(frame);
      frame = null;
    },
    dispose() {
      disposed = true;
      this.cancel();
    },
  };
}

/**
 * Decides whether a scroll event should update the "following" flag.
 *
 * A deliberate upward scroll wins even when it stays inside the near-bottom
 * band: after dragging up 40px the next streamed delta must not pull the
 * viewport back. Returning to within the band (or scrolling down) re-enables
 * following. `null` means "keep the current flag" for incidental events.
 */
export function resolveFollowAfterScroll(
  previousTop: number,
  scrollTop: number,
  distance: number,
): boolean | null {
  if (scrollTop < previousTop - 2) return false;
  if (distance < 96) return true;
  return null;
}
