import test from "node:test";
import assert from "node:assert/strict";
import { createQuoteMemory } from "../runtime/quotemem.mjs";

const client = { text: "question", data: "/store", hooks: "/adapter", url: "http://127.0.0.1:8181" };
function setup() {
  const callbacks = {}, prompts = [], replies = [], ended = [], injections = [];
  const mock = {
    prompt: async value => { prompts.push(value); return { context: "background", kind: "recall" }; },
    reply: async value => replies.push(value),
    end: async value => ended.push(value),
  };
  const memory = createQuoteMemory({ open: async () => mock, onInjection: detail => injections.push(detail) });
  const session = {
    sessionManager: { getSessionId: () => "one" },
    subscribe(fn) { callbacks.message = fn; return () => { delete callbacks.message; }; },
  };
  memory.extension({ on: (name, fn) => { callbacks[name] = fn; } });
  return { memory, session, prompts, replies, callbacks, ended, mock, injections };
}

test("recall is transient and only final visible text goes to capture", async () => {
  const { memory, session, prompts, replies, callbacks, ended } = setup();
  const messages = [{ role: "user", content: "question" }];
  await memory.run(client, session, () => false, async () => {
    const result = callbacks.context({ messages }, session);
    assert.equal(result.messages[0].content, "background");
    assert.equal(result.messages[1], messages[0]);
    assert.equal(messages.length, 1);
    assert.equal(callbacks.context({ messages }, { sessionManager: { getSessionId: () => "other" } }), undefined);
    for (const stopReason of ["toolUse", "error", "stop"]) callbacks.message({ type: "message_end",
      message: { role: "assistant", stopReason, content: [{ type: "thinking", thinking: "private" },
        { type: "text", text: stopReason }, { type: "toolCall", arguments: {} }] } });
  });
  assert.equal(callbacks.context({ messages }, session), undefined);
  assert.equal(prompts.length, 1);
  assert.equal(replies.length, 1);
  assert.deepEqual(replies[0], { ...prompts[0], text: "stop", completed: true });
  await callbacks.session_shutdown({}, session);
  assert.deepEqual(ended, [{ session: "one" }]);
});

test("only an inserted recall is reported, once per user turn across tool calls", async () => {
  const { memory, session, callbacks, mock, injections } = setup();
  const user = { role: "user", content: "question", timestamp: 1792559520000 };
  const run = send => memory.run(client, session, () => false, send);
  await run(() => {});
  await run(() => {
    callbacks.context({ messages: [] }, session);
    callbacks.context({ messages: [user] }, { sessionManager: { getSessionId: () => "other" } });
  });
  for (const kind of ["setup", "unavailable", "forget", null]) {
    mock.prompt = async () => ({ kind, context: kind ? "notice" : null });
    await run(() => callbacks.context({ messages: [user] }, session));
  }
  assert.deepEqual(injections, []);
  const context = "<quoted>\n杭州\n</quoted>";
  mock.prompt = async () => ({ kind: "recall", context });
  await run(() => {
    const first = callbacks.context({ messages: [user] }, session);
    assert.equal(first.messages[0].content, context);
    callbacks.context({ messages: [user, { role: "toolResult" }] }, session);
  });
  assert.deepEqual(injections, [{ sessionId: "one", timestamp: user.timestamp, context, url: client.url }]);
});

test("disabled, unavailable, cancelled or failed memory cannot duplicate or block a prompt", async () => {
  const { memory, session, prompts, replies, mock } = setup();
  let sent = 0;
  const send = () => { sent++; };
  await memory.run(null, session, () => false, send);
  assert.equal(prompts.length, 0);
  await memory.run(client, session, () => true, send);
  assert.equal(replies[0].completed, false);
  await assert.rejects(memory.run(client, session, () => false, () => { throw new Error("provider"); }), /provider/);
  assert.equal(replies[1].completed, false);
  mock.prompt = () => { throw new Error("offline"); };
  await memory.run(client, session, () => false, send);
  assert.equal(sent, 2);
});
