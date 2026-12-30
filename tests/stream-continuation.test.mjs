import test from "node:test";
import assert from "node:assert/strict";
import { canContinueStream, createGatewayRecovery } from "../runtime/http-retry-boundary.mjs";
import { buildStagedContinuation, redactRecoveryText } from "../runtime/network-retry.mjs";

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

test("all recovery surfaces redact credentials before clipping", () => {
  for (const secret of [
    "Authorization: Bearer private.value", "sk-private.value.more", "https://user:private@host/",
    ...["api_key", "api-key", "apikey", "key", "token", "access_token", "refresh_token", "secret"]
      .flatMap(key => ["?" + key + "=private", "?v=2&" + key + "=private"]),
    ...["api-key", "api_key", "token", "access-token", "access_token", "refresh-token", "refresh_token", "secret"]
      .flatMap(key => ["--" + key + " private", "--" + key + "=private"]),
    ...["api_key", "api-key", "token", "access_token", "refresh_token", "secret"]
      .flatMap(key => [key + "=private", key + ": private", '"' + key + '": "private"']),
  ]) {
    const entry = message => ({type: "message", message});
    const staged = buildStagedContinuation([
      entry({role: "user", content: "task"}),
      entry({role: "assistant", stopReason: "error", content: [
        {type: "text", text: "partial " + secret},
        ...["done", "unknown", "failed"].map(id => ({type: "toolCall", name: "run", id,
          arguments: {command: "fetch " + secret}})),
      ]}),
      entry({role: "toolResult", toolCallId: "done"}),
      entry({role: "toolResult", toolCallId: "failed", isError: true}),
    ]);
    assert.doesNotMatch(JSON.stringify(staged), /private|\.more|user:/, secret);
    assert.match(staged.details.confirmedTools[0], /\[redacted\]/);
    assert.match(staged.details.unconfirmedTools[0], /\[redacted\]/);
    assert.match(staged.content, /partial .*\[redacted\]/);
  }
});

test("retain diagnostic values and HTTP codes only in diagnostic context", () => {
  for (const text of ["api_key: 401", "access_token: expired", "api_key missing", "invalid api_key: 403",
    "Invalid token: 401 Unauthorized", "secret: missing.", "token: invalid,", "token: required",
    "api-key: unauthorized", "refresh_token: forbidden"]) {
    assert.equal(redactRecoveryText(text), text);
  }
  for (const text of ["token=401", "secret=expired", "token: 401.private", "token: expired.private"]) {
    assert.equal(redactRecoveryText(text), "[redacted]");
  }
});

function recoveryTurn() {
  const hooks = {}, branch = [], events = [];
  const recovery = createGatewayRecovery(() => false);
  recovery.extension({on(name, handler) { hooks[name] = handler; }});
  const sessionManager = {getBranch: () => branch};
  const session = {sessionManager, autoRetryEnabled: true, setAutoRetryEnabled(value) { this.autoRetryEnabled = value; }};
  const ctx = {sessionManager, hasPendingMessages: () => false};
  const emit = event => events.push(event);
  const boundary = recovery.bind(session, {emit, retry: emit, publishMessage: emit});
  return {events, async fail(errorMessage, write) {
    const message = {role: "assistant", stopReason: "error", errorMessage, content: write
      ? [{type: "toolCall", id: "write", name: "write", arguments: {path: "a", content: "x".repeat(9000)}}]
      : "draft"};
    const messageEntryId = String(branch.length);
    branch.push({id: messageEntryId, type: "message", message});
    boundary.observe({type: "message_end", message});
    await hooks.turn_end({message, messageEntryId}, ctx);
    return hooks.agent_before_settle({outcome: "error"}, ctx);
  }};
}

test("terminal errors block large writes even with a disconnect marker", async () => {
  for (const reason of ["HTTP 400", "HTTP 401", "403", "HTTP 404", "invalid request", "AbortError",
    "aborted", "cancelled", "unauthorized", "authentication failed"]) {
    const turn = recoveryTurn();
    assert.equal(await turn.fail(reason + " [Umeko:stream_disconnect]", true), undefined, reason);
    assert.deepEqual(turn.events, []);
  }
});

test("write, stream and write consume one shared three-stage budget", async () => {
  const turn = recoveryTurn();
  const fail = write => turn.fail("[Umeko:stream_disconnect]", write);
  assert.equal((await fail(true)).entries.at(-1).details.attempt, 1);
  assert.equal((await fail(false)).entries.at(-1).customType, "umeko-gateway-continue");
  assert.equal(turn.events.find(e => e.continuation).attempt, 2);
  assert.equal((await fail(true)).entries.at(-1).details.attempt, 3);
  assert.equal(await fail(false), undefined);
  assert.equal(await fail(true), undefined);
});
