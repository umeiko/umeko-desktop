import test from "node:test";
import assert from "node:assert/strict";
import { canContinueStream } from "../runtime/http-retry-boundary.mjs";
import { buildStagedContinuation } from "../runtime/network-retry.mjs";

test("recognize transport failures without promoting generic HTTP retry messages", () => {
  for (const text of ["IncompleteRead", "RemoteDisconnected", "ConnectionResetError", "ECONNRESET",
    "STREAM_INTERRUPTED_ERROR", "STREAM_INCOMPLETE_ERROR", "[Umeko:stream_disconnect]"]) {
    assert.equal(canContinueStream(text), true, text);
  }
  assert.equal(canContinueStream("Network error: stream interrupted"), false);
  assert.equal(canContinueStream("接收模型输出时连接中断，请稍后重试"), false);
  assert.equal(canContinueStream("Malformed response", true), false);
});

test("terminal errors during a continuation end recovery", () => {
  for (const reason of ["HTTP 400", "401", "403", "404", "invalid_request_error", "unauthorized",
    "invalid api key", "authentication failed", "AbortError", "cancelled", "[Umeko:model_quota]"]) {
    assert.equal(canContinueStream(reason + " ECONNRESET", true), false, reason);
  }
});

test("staged context preserves progress without copying credentials", () => {
  const entry = message => ({type: "message", message});
  const result = buildStagedContinuation([
    entry({role: "user", content: "task"}),
    entry({role: "assistant", content: [{type: "toolCall", name: "fetch", id: "a",
      arguments: {url: "https://example.org/?api_key=private-value"}}]}),
    entry({role: "toolResult", toolCallId: "a"}),
    entry({role: "assistant", stopReason: "error", content: "draft Bearer sensitive-value"}),
  ]);
  assert.match(result.content, /draft/);
  assert.equal(result.details.confirmedTools.length, 1);
  assert.doesNotMatch(JSON.stringify(result), /private-value|sensitive-value/);
});
