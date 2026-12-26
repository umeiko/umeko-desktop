import test from "node:test";
import assert from "node:assert/strict";
import { createQuoteMemory } from "../runtime/quotemem.mjs";

const client = { text: "question", data: "/store", hooks: "/adapter", url: "http://127.0.0.1:8181", instance: "first" };
function setup(tools, language) {
  const callbacks = {}, prompts = [], replies = [], ended = [], injections = [];
  const mock = {
    prompt: async value => { prompts.push(value); return { context: "background", kind: "recall" }; },
    reply: async value => replies.push(value),
    end: async value => ended.push(value),
  };
  const memory = createQuoteMemory({
    language, open: async () => ({ memory: mock, tools, forgetHeader: "receipt" }),
    onInjection: detail => injections.push(detail),
  });
  const session = {
    sessionManager: { getSessionId: () => "one" },
    subscribe(fn) { callbacks.message = fn; return () => { delete callbacks.message; }; },
  };
  const registered = new Map(); let enabled = ["read"];
  memory.extension({ registerTool: tool => registered.set(tool.name, tool),
    getActiveTools: () => enabled, setActiveTools: names => { enabled = names; },
    on: (name, fn) => { callbacks[name] = fn; } });
  return { memory, session, prompts, replies, callbacks, ended, mock, injections, registered, enabled: () => enabled };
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
  for (const kind of ["setup", "unavailable", null]) {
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
  assert.deepEqual(injections, [{ kind: "recall", sessionId: "one", timestamp: user.timestamp, context, url: client.url, instance: client.instance }]);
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

test("a forget question, answer and delayed receipt stay with their turn", async () => {
  const { memory, session, callbacks, mock, injections } = setup();
  const seen = [];
  const receipts = [{ status: "choose", choices: [{ n: 1, statement: "fact" }] }];
  for (const [text, kind, context] of [["forget it", "forget", "which one?"],
      ["second", "recall", "receipt and recall"]]) {
    mock.prompt = async turn => { seen.push([turn.session, turn.text]); return { kind, context, receipts }; };
    await memory.run({ ...client, text }, session, () => false, async () => {
      const messages = [{ role: "user", content: text, timestamp: seen.length }];
      assert.equal(callbacks.context({ messages }, session).messages[0].content, context);
      callbacks.context({ messages }, session);
      assert.equal(messages.length, 1);
    });
  }
  assert.deepEqual(seen, [["one", "forget it"], ["one", "second"]]);
  assert.deepEqual(injections[0].receipts, receipts);
  assert.deepEqual(injections.map(i => [i.kind, i.context]),
    [["forget", "which one?"], ["forget", "receipt and recall"]]);
});

test("tools follow the active session and destructive calls require the matching preview", async () => {
  const calls = [];
  const mcp = {
    async callTool(name) {
      calls.push(name);
      return { content: [{ type: "text", text: JSON.stringify({ token: "fixture", to_forget: [{ statement: "fact", bundled: true }], also_forgotten: ["related"], sentences_to_forget: ["a quote"] }) }] };
    },
    async close() { calls.push("close"); },
  };
  const tools = ["quotemem_search", "quotemem_forget_prepare", "quotemem_forget_confirm"].map(name =>
    ({ name, description: name, inputSchema: { type: "object" }, annotations: { destructiveHint: name.endsWith("confirm") } }));
  const { memory, session, registered, enabled } = setup(async () => ({ mcp, definitions: tools }));
  let approved = false;
  const ctx = { ...session, hasUI: true, ui: { confirm: async (title, text) => {
    assert.equal(title, "Confirm forget");
    assert.match(text, /Memories to forget .1./);
    assert.match(text, /fact .*whole memory/);
    assert.match(text, /related/);
    assert.match(text, /a quote/);
    assert.doesNotMatch(text, /to_forget/);
    assert.doesNotMatch(text, /fixture/);
    return approved;
  } } };
  const call = (name, context = ctx) => registered.get("quotemem_" + name)
    .execute("call", { token: "fixture" }, undefined, undefined, context);
  await memory.run(client, session, () => false, async () => {
    assert.deepEqual(enabled(), ["read", ...tools.map(t => t.name)]);
    await assert.rejects(call("search", { sessionManager: { getSessionId: () => "child" } }));
    await call("search");
    await assert.rejects(call("forget_confirm"));
    await call("forget_prepare");
    await assert.rejects(call("forget_confirm"));
  });
  assert.deepEqual(enabled(), ["read"]);
  await assert.rejects(call("search"));
  approved = true;
  await memory.run(client, session, () => false, async () => {
    await assert.rejects(call("forget_confirm", { ...ctx, hasUI: false }));
    await call("forget_confirm");
  });
  await memory.run(null, session, () => false, async () => assert.deepEqual(enabled(), ["read"]));
  assert.deepEqual(calls, ["quotemem_search", "quotemem_forget_prepare", "quotemem_forget_confirm", "close"]);
});

test("missing tools in a bundle leave the hooks working", async () => {
  const { memory, session, replies, enabled } = setup(async () => { throw new Error("absent"); });
  await memory.run(client, session, () => false, async () => assert.deepEqual(enabled(), ["read"]));
  assert.equal(replies.length, 1);
});

test("only the attached chat starts the queue and resets recall on compaction", async () => {
  const { memory, session, callbacks, mock } = setup();
  const events = [];
  mock.sessionStarted = ({ session }) => events.push(["start", session]);
  mock.compacted = ({ session }) => events.push(["compact", session]);
  const run = value => memory.run(value, session, () => false, async () => {});
  await run(client);
  await run(client);
  await callbacks.session_compact({}, { sessionManager: { getSessionId: () => "other" } });
  await callbacks.session_compact({}, session);
  await run(null);
  await callbacks.session_compact({}, session);
  assert.deepEqual(events, [["start", "one"], ["compact", "one"]]);
});

test("a new service on the same port closes the previous client", async () => {
  const { memory, session, ended } = setup();
  await memory.run(client, session, () => false, async () => {});
  await memory.run({ ...client, instance: "second" }, session, () => false, async () => {});
  assert.deepEqual(ended, [{ session: "one" }]);
});

test("a slow tool connection can finish after the first turn and a failed one retries", async () => {
  let tries = 0, release;
  const connected = new Promise(resolve => { release = resolve; });
  const { memory, session, enabled } = setup(async () => {
    if (++tries === 1) throw new Error("unavailable");
    return connected;
  });
  const run = () => memory.run(client, session, () => false, async () => enabled());
  await run();
  const rescue = setTimeout(release, 2000);
  try {
    const start = performance.now();
    await run();
    assert.ok(performance.now() - start < 1000);
    assert.equal(tries, 2);
    release({ definitions: [{ name: "quotemem_search" }] });
    await memory.run(client, session, () => false, async () => {
      assert.deepEqual(enabled(), ["read", "quotemem_search"]);
    });
    assert.equal(tries, 2);
  } finally { clearTimeout(rescue); }
});

test("tool discovery failing between turns retries on the very next turn", async () => {
  let attempts = 0, fail;
  const pending = new Promise((_, reject) => { fail = reject; });
  const { memory, session, enabled } = setup(async () => {
    if (++attempts === 1) return pending;
    return { definitions: [{ name: "quotemem_search" }] };
  });
  const run = expected => memory.run(client, session, () => false, async () => {
    assert.deepEqual(enabled(), expected);
  });
  await run(["read"]);
  fail(new Error("initialization timed out"));
  await new Promise(resolve => setImmediate(resolve));
  await run(["read", "quotemem_search"]);
  assert.equal(attempts, 2);
});

test("the confirmation lists each affected photo and its outcome in the UI language", async () => {
  const photos = ["deleted", "review", "untagged"].map((fate, i) => ({
    item_id: "photo-" + i, added_ms: 1735689600000, w: 512, h: 384, fate,
    removed_tags: i === 2 ? ["tag-one"] : [],
  }));
  const mcp = { async callTool() {
    return { content: [{ text: JSON.stringify({ token: "test-plan", photo_fates: photos }) }] };
  } };
  const definitions = ["quotemem_forget_prepare", "quotemem_forget_confirm"].map(name => ({ name }));
  const { memory, session, registered } = setup(async () => ({ mcp, definitions }), () => "zh");
  let preview;
  const ctx = { ...session, hasUI: true, ui: { confirm: async (_, text) => { preview = text; return false; } } };
  await memory.run(client, session, () => false, async () => {
    const call = name => registered.get(name).execute("id", { token: "test-plan" }, undefined, undefined, ctx);
    await call("quotemem_forget_prepare");
    await assert.rejects(call("quotemem_forget_confirm"), /not confirmed/);
  });
  assert.match(preview, /涉及的照片 \(3\)/);
  assert.match(preview, /photo-0 .*512×384 .*永久删除整张照片/);
  assert.match(preview, /photo-1 .*需要复核/);
  assert.match(preview, /photo-2 .*移除标签/);
  assert.match(preview, /tag-one/);
  assert.doesNotMatch(preview, /test-plan|photo_fates|untagged/);
});
