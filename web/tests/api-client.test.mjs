import assert from "node:assert/strict";
import test from "node:test";
import { apiErrorMessage, apiGet, apiPostForm, apiPostJson, waitForBackendReadiness } from "../lib/api-client.ts";

test("deadline covers a response body that stalls after HTTP headers", async () => {
  const previous = globalThis.fetch;
  globalThis.fetch = async (_url, { signal }) => ({
    text: () => new Promise((_resolve, reject) => signal.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")), { once: true })),
  });
  try { await assert.rejects(apiGet("/test", { timeoutMs: 20 }), { kind: "timeout" }); }
  finally { globalThis.fetch = previous; }
});
test("caller cancellation stays active while receiving the body", async () => {
  const previous = globalThis.fetch;
  const controller = new AbortController();
  globalThis.fetch = async (_url, { signal }) => ({
    text: () => new Promise((_resolve, reject) => {
      signal.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")), { once: true });
      controller.abort();
    }),
  });
  try { await assert.rejects(apiGet("/test", { signal: controller.signal }), { kind: "aborted" }); }
  finally { globalThis.fetch = previous; }
});
test("successful response and structured failure remain readable; POST is never retried", async () => {
  const previous = globalThis.fetch;
  let calls = 0;
  globalThis.fetch = async () => { calls++; return new Response(JSON.stringify({ error: { message: "busy", code: "BUSY" } }), { status: 503, headers: { "retry-after": "2" } }); };
  try {
    await assert.rejects(apiPostJson("/test", {}), { kind: "http", code: "BUSY", retryAfterMs: 2000 });
    assert.equal(calls, 1);
    globalThis.fetch = async () => Response.json({ ok: true });
    assert.deepEqual(await apiGet("/test"), { ok: true });
  } finally { globalThis.fetch = previous; }
});

test("disabled hosted capability gives a local-run instruction instead of a retry countdown", async () => {
  const previous = globalThis.fetch;
  let calls = 0;
  globalThis.fetch = async () => {
    calls++;
    return new Response(JSON.stringify({ error: { code: "DG_CAPABILITY_DISABLED", message: "disabled" } }), {
      status: 503,
      headers: { "retry-after": "60" },
    });
  };
  try {
    await assert.rejects(apiPostJson("/api/v1/solid/designs/run", {}), error => {
      const message = apiErrorMessage(error, "failed");
      assert.match(message, /비활성화/);
      assert.match(message, /로컬 실행/);
      assert.doesNotMatch(message, /다시 시도|준비되지|60초/);
      return true;
    });
    assert.equal(calls, 1);
  } finally { globalThis.fetch = previous; }
});

test("readiness stops polling an explicitly disabled capability", async () => {
  const previousFetch = globalThis.fetch;
  const previousWindow = globalThis.window;
  globalThis.window = globalThis;
  const progress = [];
  let calls = 0;
  globalThis.fetch = async () => {
    calls++;
    return new Response(JSON.stringify({ error: { code: "DG_CAPABILITY_DISABLED", message: "disabled" } }), { status: 503 });
  };
  try {
    await assert.rejects(waitForBackendReadiness({ domainId: "solid_part", deadlineMs: 50, onProgress: update => progress.push(update) }), { code: "DG_CAPABILITY_DISABLED" });
    assert.equal(calls, 1);
    assert.deepEqual(progress.map(update => update.phase), ["checking"]);
  } finally {
    globalThis.fetch = previousFetch;
    if (previousWindow === undefined) delete globalThis.window;
    else globalThis.window = previousWindow;
  }
});

test("busy JSON and upload requests report the queue delay without replaying", async t => {
  const fetch = t.mock.method(globalThis, "fetch", async () =>
    Response.json({ error: { code: "DG_SERVER_BUSY" } }, {
      status: 503,
      headers: { "Retry-After": "7" },
    })
  );
  for (const send of [
    () => apiPostJson("/api/v1/designs/run", {}),
    () => apiPostForm("/api/v1/artifacts/audit", new FormData()),
  ]) {
    await assert.rejects(send(), error => {
      const message = apiErrorMessage(error, "failed");
      assert.match(message, /다른 CAD 작업.*7초 후 수동으로 다시 시도/);
      assert.doesNotMatch(message, /비활성화|준비되지/);
      return true;
    });
  }
  assert.equal(fetch.mock.callCount(), 2);
});

test("an unclassified 503 keeps the generic readiness guidance", async t => {
  t.mock.method(globalThis, "fetch", async () => new Response(null, { status: 503 }));
  await assert.rejects(apiGet("/api/v1/ready"), error => {
    const message = apiErrorMessage(error, "failed");
    assert.match(message, /준비되지.*잠시 후 수동으로 다시 시도/);
    assert.doesNotMatch(message, /다른 CAD 작업|비활성화/);
    return true;
  });
});
