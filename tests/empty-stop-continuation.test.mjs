import test from "node:test";
import assert from "node:assert/strict";
import { fixture } from "./retry-bridge-fixture.mjs";

const stopFixture = t => fixture(t, { realClock: true });

test("empty stop after read continues once, including whitespace and thinking alone", { timeout: 60000 }, async t => {
  const f = await stopFixture(t);
  for (const [id, reply] of [["empty", { content: "" }], ["spaces", { content: " \n " }],
    ["thinking", { content: "", thinking: "Reviewing the file" }]]) {
    const start = f.calls.length;
    const events = await f.command({ type: "prompt", text: "Read the file: " + id },
      [{ tool: id }, reply, { content: "Read successfully" }]);
    assert.equal(f.calls.length - start, 3);
    const result = f.calls[start + 1].body.messages.at(-1);
    assert.equal(result.role, "tool");
    assert.equal(result.tool_call_id, id);
    assert.match(JSON.stringify(result.content), /fixture/);
    assert.match(JSON.stringify(f.calls[start + 2].body.messages.at(-1)), /Continue the original task from the tool result/);
    assert.ok(events.some(e => e.type === "pi_event" && e.role === "toolResult" && e.event === "message_end"));
    assert.ok(events.some(e => e.type === "message" && e.role === "assistant" && e.text === "Read successfully"));
    if (reply.thinking) assert.ok(events.some(e => e.thinking === reply.thinking));
  }
});

test("empty stop budget survives a second empty stop and resets only for new input", { timeout: 60000 }, async t => {
  const f = await stopFixture(t);
  const empty = { content: "" };
  await f.command({ type: "prompt", text: "Read twice" }, [{ tool: "first" }, empty, empty]);
  assert.equal(f.calls.length, 3);
  await f.command({ type: "prompt", text: "Plain chat" }, [empty]);
  assert.equal(f.calls.length, 4);
  await f.command({ type: "prompt", text: "Read again" }, [{ tool: "second" }, empty, {}]);
  assert.equal(f.calls.length, 7);
  await f.command({ type: "prompt", text: "Visible reply" }, [{ tool: "third" }, { content: " Done " }]);
  assert.equal(f.calls.length, 9);
});

test("empty stop and length have independent budgets within one prompt", { timeout: 60000 }, async t => {
  const f = await stopFixture(t);
  const empty = { content: "" };
  await f.command({ type: "prompt", text: "Read and continue" }, [
    { tool: "read-limit" }, empty, { content: "Partial", finish: "length" }, empty,
  ]);
  assert.equal(f.calls.length, 4);
  assert.match(JSON.stringify(f.calls[3].body.messages.at(-1)), /stopReason=length/);
});

test("empty stop recovery leaves errors and in-flight cancellation alone", { timeout: 60000 }, async t => {
  const f = await stopFixture(t);
  for (const [reason, reply] of [["error", { status: 400, error: "Invalid request" }],
    ["aborted", { input: { type: "abort" } }]]) {
    const start = f.calls.length;
    const events = await f.command({ type: "prompt", text: "Read before " + reason }, [{ tool: reason }, reply]);
    assert.equal(f.calls.length - start, 2);
    assert.ok(events.some(e => e.type === "pi_event" && e.event === "message_end" && e.stopReason === reason));
  }
});

test("empty stop yields to queued user input after read", { timeout: 60000 }, async t => {
  const f = await stopFixture(t);
  for (const type of ["native-steer", "follow-up"]) {
    const start = f.calls.length;
    const { promise, resolve } = Promise.withResolvers();
    const input = { type, text: "New instruction " + type, messageId: type };
    await f.command({ type: "prompt", text: "Read before " + type },
      [{ tool: type }, { content: "", input, queued: promise }, {}], event => {
        if (event.type === "queue" && event.items.some(item => item.id === type)) resolve();
      });
    assert.equal(f.calls.length - start, 3);
    const messages = f.calls[start + 2].body.messages;
    assert.ok(JSON.stringify(messages.at(-1)).includes(input.text));
    assert.doesNotMatch(JSON.stringify(messages), /Continue the original task from the tool result/);
  }
});

test("a second tool cannot replenish the empty stop budget", { timeout: 60000 }, async t => {
  const f = await stopFixture(t);
  const events = await f.command({ type: "prompt", text: "Read both files" },
    [{ tool: "one" }, { content: "" }, { tool: "two" }, { content: "" }]);
  assert.equal(f.calls.length, 4);
  assert.match(JSON.stringify(f.calls[2].body.messages.at(-1)), /Continue the original task from the tool result/);
  assert.equal(f.calls[3].body.messages.at(-1).tool_call_id, "two");
  assert.equal(events.filter(e => e.event === "tool_execution_end").length, 2);
});

test("a completed read does not qualify the next user or background task", { timeout: 60000 }, async t => {
  const f = await stopFixture(t);
  for (const next of [{ type: "prompt", text: "Plain chat" },
    { type: "background-job-results", results: [{ id: "job", status: "completed", exitCode: 0 }] }]) {
    const start = f.calls.length;
    await f.command({ type: "prompt", text: "Read first" }, [{ tool: next.type }, { content: "Done" }]);
    const events = await f.command(next, [{ content: "" }]);
    assert.equal(f.calls.length - start, 3);
    assert.ok(events.some(e => e.event === "message_start" && e.role === (next.type === "prompt" ? "user" : "custom")));
    assert.ok(events.some(e => e.event === "message_end" && e.stopReason === "stop"));
  }
});

test("a truncated call neither qualifies as execution nor erases an earlier read", { timeout: 60000 }, async t => {
  const f = await stopFixture(t);
  const truncated = { lengthToolCall: { name: "read", rawArgs: '{"path":"unfinished' } };
  const events = await f.command({ type: "prompt", text: "Read a file" }, [truncated, { content: "" }]);
  assert.equal(f.calls.length, 2);
  assert.ok(events.some(e => e.event === "message_end" && e.role === "toolResult"));
  // Pi emits execution events even for its synthetic truncation error.
  const result = f.calls[1].body.messages.find(m => m.role === "tool");
  assert.equal(result.tool_call_id, "write-len-1");
  assert.match(JSON.stringify(result.content), /was not executed.*output token limit/);
  await f.command({ type: "prompt", text: "Read more" },
    [{ tool: "real" }, truncated, { content: "" }, { content: "Done" }]);
  assert.equal(f.calls.length, 6);
  assert.match(JSON.stringify(f.calls[5].body.messages.at(-1)), /Continue the original task from the tool result/);
});

// Installed in the child observer. Hold Pi's real input handoff until the
// extension has decided, then finish it before Pi drains the native queues.
function observeBoundary(session) {
  const dispatch = session._dispatchTurnEndBoundary;
  const queue = session._queueUserInput;
  const abort = session.abort;
  const entered = Promise.withResolvers();
  const release = Promise.withResolvers();
  let delivery;
  session._queueUserInput = function(...args) {
    delivery = release.promise.then(() => queue.apply(this, args));
    entered.resolve("input");
    return delivery;
  };
  session.abort = function(...args) {
    const result = abort.apply(this, args);
    entered.resolve("abort");
    return result;
  };
  session._dispatchTurnEndBoundary = async function(message, results) {
    if (message.stopReason !== "stop" || message.content.some(block => block.text)) {
      return dispatch.call(this, message, results);
    }
    process.stdout.write(JSON.stringify({ type: "empty_boundary" }) + "\n");
    const action = await entered.promise;
    try {
      const continued = await dispatch.call(this, message, results);
      process.stdout.write(JSON.stringify({ type: "boundary_decision", action, continued }) + "\n");
      return continued;
    } finally {
      release.resolve();
      await delivery;
    }
  };
}

test("empty stop yields while native input is still being submitted", { timeout: 60000 }, async t => {
  for (const type of ["native-steer", "follow-up"]) {
    const f = await fixture(t, { realClock: true, observeSession: observeBoundary });
    const events = await f.command({ type: "prompt", text: "Read first" },
      [{ tool: type }, { content: "" }, { content: "Delivered" }], (event, send) => {
        if (event.type === "empty_boundary") send({ type, messageId: type, text: "Incoming instruction" });
      });
    assert.ok(events.some(e => e.type === "boundary_decision" && e.action === "input" && e.continued === false));
    assert.equal(f.calls.length, 3);
    const messages = f.calls[2].body.messages;
    assert.match(JSON.stringify(messages.at(-1)), /Incoming instruction/);
    assert.doesNotMatch(JSON.stringify(messages), /Continue the original task from the tool result/);
  }
});

test("cancelling at the empty turn boundary prevents continuation", { timeout: 60000 }, async t => {
  const f = await fixture(t, { realClock: true, observeSession: observeBoundary });
  const events = await f.command({ type: "prompt", text: "Read then cancel" },
    [{ tool: "cancel" }, { content: "" }], (event, send) => {
      if (event.type === "empty_boundary") send({ type: "abort" });
    });
  assert.ok(events.some(e => e.type === "boundary_decision" && e.action === "abort" && e.continued === false));
  assert.equal(f.calls.length, 2);
});
