import test from "node:test";
import assert from "node:assert/strict";
import { canContinueStream, createGatewayRecovery } from "../runtime/http-retry-boundary.mjs";
import { buildStagedContinuation, displayError, redactRecoveryText } from "../runtime/network-retry.mjs";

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

const escapedSecrets = [
  '--token "first \\"second', 'api_key="part1 \\"part2', "access_token='a \\'b",
  '--token "first \\"second"', 'api_key="part1 \\"part2"', "access_token='a \\'b'",
];

test("all recovery surfaces redact credentials before clipping", () => {
  for (const secret of [
    ...escapedSecrets,
    '--token "first second', 'api_key="first second', "access_token='part1 part2",
    'Bearer "first second', "Bearer 'part1 part2", "--token 'part1 part2",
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
    assert.doesNotMatch(JSON.stringify(staged), /second|part1|part2/, secret);
    assert.match(staged.details.confirmedTools[0], /\[redacted\]/);
    assert.match(staged.details.unconfirmedTools[0], /\[redacted\]/);
    assert.match(staged.content, /partial .*\[redacted\]/);
    if (escapedSecrets.includes(secret)) {
      assert.deepEqual(staged.details.confirmedTools, ["run(fetch [redacted])"]);
      assert.deepEqual(staged.details.unconfirmedTools, ["run(fetch [redacted])"]);
      assert.ok(staged.content.includes('Interrupted excerpt: "partial [redacted]"'));
      assert.equal(staged.content.split("run(fetch [redacted])").length - 1, 3);
    }
  }
});

test("display errors scrub truncated values through the line ending only", () => {
  for (const secret of ['--token "first second', 'api_key="first second', "access_token='part1 part2",
    'Bearer "first second', "Bearer 'part1 part2", '--token "first\\', ...escapedSecrets]) {
    assert.equal(displayError("[Umeko:stream_disconnect] " + secret), "[redacted]");
    assert.equal(displayError(secret + "\r\nHTTP 401"), "[redacted]\r\nHTTP 401");
  }
  assert.equal(displayError('Bearer "first second" HTTP 401'), "[redacted] HTTP 401");
  assert.equal(displayError('--token "first \\"second" HTTP 401'), "[redacted] HTTP 401");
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

test("byte counts allow interrupted writes and stream continuation", async () => {
  for (const reason of ["IncompleteRead(400 bytes read, 12 more expected)",
    "IncompleteRead(401 bytes read, 8 more expected)", "IncompleteRead(404 bytes read, 1 more expected)",
    ...[400, 401, 404].map(bytes => `[Umeko:stream_disconnect] IncompleteRead(${bytes} bytes read, 12 more expected)`)]) {
    assert.equal(canContinueStream(reason), true, reason);
    const result = await recoveryTurn().fail(reason, true);
    assert.equal(result.entries.at(-1).customType, "umeko-write-too-large-recovery");
  }
});

test("terminal errors block large writes even with a disconnect marker", async () => {
  for (const reason of ["HTTP 400", "HTTP 401", "403", "HTTP 404", "invalid request", "AbortError",
    '{"status":404}', "statusCode=422", "400 malformed request", "401 Invalid credentials",
    "404 Resource not found", "422 Unprocessable Content",
    "400 Bad Request", "status 400", "status_code=401", "Error 403 Forbidden", "404 Not Found",
    "422 Unprocessable Entity", "invalid_request_error", "authentication_error",
    "aborted", "cancelled", "unauthorized", "authentication failed"]) {
    for (const message of [reason + " [Umeko:stream_disconnect]", "[Umeko:stream_disconnect] " + reason,
      "[Umeko:gateway_timeout] " + reason]) {
      assert.equal(canContinueStream(message), false, message);
      const turn = recoveryTurn();
      assert.equal(await turn.fail(message, true), undefined, message);
      assert.deepEqual(turn.events, []);
    }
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
