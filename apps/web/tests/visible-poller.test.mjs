import assert from "node:assert/strict";
import test from "node:test";

import { createVisiblePoller } from "../lib/visible-poller.mjs";

function harness() {
  const listeners = new Set();
  const timers = new Map();
  let nextTimer = 1;
  const documentRef = {
    hidden: false,
    addEventListener(name, listener) { if (name === "visibilitychange") listeners.add(listener); },
    removeEventListener(name, listener) { if (name === "visibilitychange") listeners.delete(listener); },
    setHidden(hidden) {
      this.hidden = hidden;
      for (const listener of listeners) listener();
    },
  };
  return {
    documentRef,
    timers,
    listeners,
    setTimeoutFn(callback, delay) { const id = nextTimer++; timers.set(id, { callback, delay }); return id; },
    clearTimeoutFn(id) { timers.delete(id); },
    fireTimer() {
      const [id, timer] = timers.entries().next().value;
      timers.delete(id);
      timer.callback();
    },
  };
}

test("polls every five seconds without overlapping requests", async () => {
  const clock = harness();
  let calls = 0;
  let finish;
  const poller = createVisiblePoller({
    run: () => { calls += 1; return new Promise((resolve) => { finish = resolve; }); },
    documentRef: clock.documentRef,
    setTimeoutFn: clock.setTimeoutFn,
    clearTimeoutFn: clock.clearTimeoutFn,
  });

  poller.start();
  assert.equal(clock.timers.size, 1);
  assert.equal([...clock.timers.values()][0].delay, 5_000);
  clock.fireTimer();
  assert.equal(calls, 1);
  assert.equal(clock.timers.size, 0, "no timer is queued while the request is running");
  await Promise.resolve();
  assert.equal(calls, 1);
  finish();
  await Promise.resolve();
  await Promise.resolve();
  assert.equal(clock.timers.size, 1, "the next poll is scheduled only after completion");
  poller.stop();
});

test("pauses while hidden, refreshes on return, and cleans up", async () => {
  const clock = harness();
  let calls = 0;
  const poller = createVisiblePoller({
    run: () => { calls += 1; },
    documentRef: clock.documentRef,
    setTimeoutFn: clock.setTimeoutFn,
    clearTimeoutFn: clock.clearTimeoutFn,
  });

  poller.start();
  clock.documentRef.setHidden(true);
  assert.equal(clock.timers.size, 0);
  clock.documentRef.setHidden(false);
  await Promise.resolve();
  await Promise.resolve();
  assert.equal(calls, 1, "returning to a visible tab refreshes immediately");
  assert.equal(clock.timers.size, 1);
  poller.stop();
  assert.equal(clock.timers.size, 0);
  assert.equal(clock.listeners.size, 0);
});

test("reports failures and continues polling", async () => {
  const clock = harness();
  const errors = [];
  const poller = createVisiblePoller({
    run: () => { throw new Error("offline"); },
    onError: (error) => errors.push(error),
    documentRef: clock.documentRef,
    setTimeoutFn: clock.setTimeoutFn,
    clearTimeoutFn: clock.clearTimeoutFn,
  });

  poller.start();
  clock.fireTimer();
  await Promise.resolve();
  await Promise.resolve();
  assert.equal(errors.length, 1);
  assert.equal(clock.timers.size, 1);
  poller.stop();
});
