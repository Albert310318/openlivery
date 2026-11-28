/**
 * Poll only while the page is visible. A new timer is scheduled after the
 * previous request settles, so slow requests can never overlap or build up.
 *
 * @param {{
 *   run: () => void | Promise<void>,
 *   onError?: (error: unknown) => void,
 *   intervalMs?: number,
 *   documentRef?: Pick<Document, "hidden" | "addEventListener" | "removeEventListener">,
 *   setTimeoutFn?: typeof setTimeout,
 *   clearTimeoutFn?: typeof clearTimeout,
 * }} options
 */
export function createVisiblePoller({
  run,
  onError = () => {},
  intervalMs = 5_000,
  documentRef = document,
  setTimeoutFn = setTimeout,
  clearTimeoutFn = clearTimeout,
}) {
  let stopped = true;
  let timer = null;
  let running = false;

  function clearTimer() {
    if (timer !== null) clearTimeoutFn(timer);
    timer = null;
  }

  function schedule() {
    clearTimer();
    if (!stopped && !documentRef.hidden) timer = setTimeoutFn(tick, intervalMs);
  }

  async function tick() {
    timer = null;
    if (stopped || documentRef.hidden || running) return;
    running = true;
    try {
      await run();
    } catch (error) {
      onError(error);
    } finally {
      running = false;
      schedule();
    }
  }

  function visibilityChanged() {
    clearTimer();
    if (!documentRef.hidden) void tick();
  }

  return {
    start() {
      if (!stopped) return;
      stopped = false;
      documentRef.addEventListener("visibilitychange", visibilityChanged);
      schedule();
    },
    stop() {
      if (stopped) return;
      stopped = true;
      clearTimer();
      documentRef.removeEventListener("visibilitychange", visibilityChanged);
    },
  };
}
