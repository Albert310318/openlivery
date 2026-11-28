declare module "@/lib/visible-poller.mjs" {
  export type VisiblePollerOptions = {
    run: () => void | Promise<void>;
    onError?: (error: unknown) => void;
    intervalMs?: number;
    documentRef?: Pick<Document, "hidden" | "addEventListener" | "removeEventListener">;
    setTimeoutFn?: typeof setTimeout;
    clearTimeoutFn?: typeof clearTimeout;
  };

  export function createVisiblePoller(options: VisiblePollerOptions): {
    start(): void;
    stop(): void;
  };
}
