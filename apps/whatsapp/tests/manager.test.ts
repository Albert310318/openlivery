import assert from "node:assert/strict";
import test from "node:test";
import { assertChannelMayOpen, restoreChannels } from "../src/manager.js";

const PAPELERIA_MV_CLIENT_ID = "f9bdf51d-f854-4c40-babd-4accd0e705f5";
const PAPELERIA_MV_AGENT_ID = "c24ea64c-18d9-4d19-9bc3-5c54b82a3d45";
const CHANNEL_ID = "1f78e626-5b58-4ee9-bcf3-5e8be1d5b143";

function config(overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    id: CHANNEL_ID,
    client_id: PAPELERIA_MV_CLIENT_ID,
    agent_id: PAPELERIA_MV_AGENT_ID,
    enabled: true,
    test_mode_enabled: true,
    auth_state: { creds: "restored-session" },
    ...overrides,
  };
}

test("blocks Papeleria MV session restoration when test mode is disabled", () => {
  assert.throws(
    () => assertChannelMayOpen(CHANNEL_ID, config({ test_mode_enabled: false })),
    /test mode must be active/,
  );
});

test("restoration reaches the same fail-closed guard before a socket or status update", async () => {
  const originalFetch = globalThis.fetch;
  const requested: string[] = [];
  globalThis.fetch = async (input) => {
    const url = String(input);
    requested.push(url);
    if (url.endsWith("/channels")) {
      return new Response(JSON.stringify([{ id: CHANNEL_ID }]), { status: 200 });
    }
    if (url.endsWith(`/channels/${CHANNEL_ID}`)) {
      return new Response(JSON.stringify(config({ test_mode_enabled: false })), { status: 200 });
    }
    throw new Error(`Unexpected bridge request: ${url}`);
  };
  try {
    await restoreChannels();
  } finally {
    globalThis.fetch = originalFetch;
  }
  assert.equal(requested.length, 2);
  assert.match(requested[0] || "", /\/api\/internal\/whatsapp\/channels$/);
  assert.match(requested[1] || "", new RegExp(`/channels/${CHANNEL_ID}$`));
});

test("blocks Papeleria MV session restoration for a different agent", async () => {
  const originalFetch = globalThis.fetch;
  const requested: string[] = [];
  globalThis.fetch = async (input) => {
    const url = String(input);
    requested.push(url);
    if (url.endsWith("/channels")) {
      return new Response(JSON.stringify([{ id: CHANNEL_ID }]), { status: 200 });
    }
    if (url.endsWith(`/channels/${CHANNEL_ID}`)) {
      return new Response(JSON.stringify(config({ agent_id: "3dcf9182-47e7-4f9d-a5e9-b0d75c06343e" })), { status: 200 });
    }
    throw new Error(`Unexpected bridge request: ${url}`);
  };
  try {
    await restoreChannels();
  } finally {
    globalThis.fetch = originalFetch;
  }
  assert.equal(requested.length, 2);
  assert.match(requested[0] || "", /\/api\/internal\/whatsapp\/channels$/);
  assert.match(requested[1] || "", new RegExp(`/channels/${CHANNEL_ID}$`));
});

test("allows Papeleria MV session restoration only with the exact active configuration", () => {
  assert.doesNotThrow(() => assertChannelMayOpen(CHANNEL_ID, config()));
});

test("fails closed when the authorization configuration is incomplete", () => {
  assert.throws(() => assertChannelMayOpen(CHANNEL_ID, config({ agent_id: undefined })), /authorization is incomplete/);
  assert.throws(() => assertChannelMayOpen(CHANNEL_ID, config({ test_mode_enabled: undefined })), /authorization is incomplete/);
  assert.throws(() => assertChannelMayOpen(CHANNEL_ID, config({ client_id: undefined })), /configuration is incomplete/);
});

test("does not restrict conventional QR channels of other clients", () => {
  assert.doesNotThrow(() => assertChannelMayOpen(CHANNEL_ID, config({
    client_id: "531d3d06-2ccd-4334-bf03-d293fe461b8e",
    agent_id: "another-agent",
    test_mode_enabled: false,
  })));
});
