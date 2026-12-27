import test from "node:test";
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { createServer } from "node:http";
import { once } from "node:events";
import { existsSync, mkdtempSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

// Real Pi 1.5.2 through the packaged bridge, with a local SSE model whose
// tools wait for gate files. Each case checks which model request carries a
// message sent while the task runs.
const root = fileURLToPath(new URL("../", import.meta.url));
const release = join(root, "runtime/releases/coding-1.5.2");
const MODEL = "demo-model";
const quote = value => `'${String(value).replace(/'/g, `'\\''`)}'`;

async function startBridge(t, { memory = false } = {}) {
  assert.deepEqual(readFileSync(join(release, "bridge.mjs")), readFileSync(join(root, "runtime/bridge.mjs")),
    "Run prepare_runtime.py before testing a changed bridge");
  const dir = mkdtempSync(join(tmpdir(), "umeko-running-input-")), agentDir = join(dir, "agent");
  mkdirSync(agentDir);
  const requests = [];
  let quoteMem;
  if (memory) {
    const hooks = join(dir, "hooks.mjs");
    writeFileSync(hooks, `import {appendFileSync} from "node:fs";
      const log = row => appendFileSync(new URL("./turns.jsonl", import.meta.url), JSON.stringify(row)+"\\n");
      export const makeLog = () => () => {};
      export const resolveSettings = () => ({});
      export const hookToolServer = () => null;
      export class HookMemory {
        async prompt({text,turn}) { log({prompt:text,turn}); return {kind:"forget",context:"receipt:"+text}; }
        async reply({text,turn}) { log({reply:text,turn}); }
        async end() {}
      }`);
    quoteMem = { hooks, data: dir, url: "http://127.0.0.1:8181", instance: "fixture" };
  }
  const server = createServer(async (req, res) => {
    let raw = ""; for await (const chunk of req) raw += chunk;
    const body = JSON.parse(raw);
    const common = { id: "fixture", object: "chat.completion.chunk", created: 1, model: MODEL };
    const chunk = (delta, finish = null) => `data: ${JSON.stringify({ ...common, choices: [{ index: 0, delta, finish_reason: finish }] })}\n\n`;
    res.writeHead(200, { "Content-Type": "text/event-stream" });
    res.write(chunk({ role: "assistant" }));
    requests.push({
      body, res,
      tools(calls) {
        res.end(chunk({ content: null, tool_calls: calls.map((call, index) => ({ index, id: call.id, type: "function",
          function: { name: "bash", arguments: JSON.stringify({ command: gateCommand(call.id), timeout: 60 }) } })) })
          + chunk({}, "tool_calls") + "data: [DONE]\n\n");
      },
      partial(text) { res.write(chunk({ content: text })); },
      text(text) { if (!res.destroyed) res.end(chunk({ content: text }) + chunk({}, "stop") + "data: [DONE]\n\n"); },
    });
  });
  server.listen(0, "127.0.0.1"); await once(server, "listening");
  const gateCommand = name => {
    const started = join(dir, name + ".started").replaceAll("\\", "/"), go = join(dir, name + ".go").replaceAll("\\", "/");
    const code = `const fs=require("node:fs");fs.writeFileSync(${JSON.stringify(started)},"1");` +
      `const t=setInterval(()=>{if(fs.existsSync(${JSON.stringify(go)})){clearInterval(t);console.log("${name} finished");process.exit(0)}},25);`;
    return `${quote(process.execPath.replaceAll("\\", "/"))} -e ${quote(code)}`;
  };
  const bridge = spawn(process.execPath, [join(release, "bridge.mjs")], { cwd: dir, stdio: ["pipe", "pipe", "pipe"], windowsHide: true });
  const events = [];
  let buffer = "", stderr = "";
  bridge.stderr.on("data", value => { stderr = (stderr + value).slice(-2000); });
  bridge.stdout.on("data", value => {
    buffer += value;
    let index;
    while ((index = buffer.indexOf("\n")) >= 0) {
      const line = buffer.slice(0, index); buffer = buffer.slice(index + 1);
      if (line.startsWith("{")) {
        const event = JSON.parse(line);
        events.push(event);
        if (event.type === "loop_review") send({ type: "loop_review_response", id: event.id });
      }
    }
  });
  const send = payload => bridge.stdin.write(JSON.stringify(payload) + "\n");
  const wait = async (predicate, label) => {
    const deadline = Date.now() + 30000;
    while (!predicate()) {
      if (bridge.exitCode !== null) throw new Error("Bridge exited: " + stderr);
      if (Date.now() > deadline) throw new Error(`Timed out waiting for ${label}: ${JSON.stringify(events.slice(-5))} ${stderr}`);
      await new Promise(resolve => setTimeout(resolve, 20));
    }
  };
  const started = name => wait(() => existsSync(join(dir, name + ".started")), name + " to start");
  const go = name => writeFileSync(join(dir, name + ".go"), "go");
  const input = (type, text) => send({ type, text, images: [], model: MODEL, reasoningEffort: "off", messageId: text,
    ...(quoteMem ? { quoteMem: { ...quoteMem, text } } : {}) });
  const queued = () => events.findLast(event => event.type === "queue")?.items || [];
  t.after(async () => {
    for (const item of requests) if (!item.res.writableEnded) item.res.destroy();
    for (const name of ["one", "two", "first", "second"]) if (existsSync(join(dir, name + ".started"))) go(name);
    if (bridge.exitCode === null) { send({ type: "shutdown" }); await once(bridge, "exit"); }
    server.closeAllConnections(); await new Promise(resolve => server.close(resolve));
    await rm(dir, { recursive: true, force: true, maxRetries: 12, retryDelay: 100 });
  });
  send({ type: "prompt", text: "Run the fixture task", ...(quoteMem ? { quoteMem: { ...quoteMem, text: "Run the fixture task" } } : {}), gateway: `http://127.0.0.1:${server.address().port}/`, token: "fixture",
    workspace: dir, defaultCwd: dir, agentDir, sessionDir: join(dir, "sessions"),
    model: MODEL, models: [{ id: MODEL, contextWindow: 128000 }], agent: { safeMode: true }, reasoningEffort: "off" });
  return { requests, events, send, wait, started, go, input, queued, dir };
}

// Index of the user message containing text, and of the last tool result.
function positions(request, text) {
  const messages = request.body.messages;
  return {
    user: messages.findIndex(message => message.role === "user" && JSON.stringify(message.content).includes(text)),
    lastTool: messages.findLastIndex(message => message.role === "tool"),
    tools: messages.filter(message => message.role === "tool").map(message => message.tool_call_id),
  };
}

test("insert-after-tools reaches the model after each round's tools and after a text stream; follow-up waits for the task", { timeout: 90000 }, async t => {
  const run = await startBridge(t);
  await run.wait(() => run.requests.length === 1, "the first model request");
  run.requests[0].tools([{ id: "one" }]);
  await run.started("one");
  run.input("native-steer", "steer during round one");
  run.input("follow-up", "follow after the task");
  await run.wait(() => run.queued().length === 2, "both messages queued");
  assert.deepEqual(run.queued().map(({ id, mode }) => ({ id, mode })), [
    { id: "steer during round one", mode: "steering" }, { id: "follow after the task", mode: "followUp" }]);
  assert.equal(run.requests.length, 1, "Steering interrupted the running tool");
  run.go("one");
  await run.wait(() => run.requests.length === 2, "the round-two request");
  const second = positions(run.requests[1], "steer during round one");
  assert.ok(second.user > second.lastTool && second.tools.includes("one"), "Steering arrived after round one's tool result");
  assert.equal(positions(run.requests[1], "follow after the task").user, -1);

  run.requests[1].tools([{ id: "two" }]);
  await run.started("two");
  run.input("native-steer", "steer during round two");
  await run.wait(() => run.queued().some(item => item.id === "steer during round two"), "the second steering row");
  run.go("two");
  await run.wait(() => run.requests.length === 3, "the round-three request");
  const third = positions(run.requests[2], "steer during round two");
  assert.ok(third.user > third.lastTool && third.tools.includes("two"));
  assert.equal(positions(run.requests[2], "follow after the task").user, -1);

  run.requests[2].partial("Writing a long answer ");
  await run.wait(() => run.events.some(event => event.type === "delta" && event.text.includes("long answer")), "the text stream");
  run.input("native-steer", "steer during the text");
  await run.wait(() => run.queued().some(item => item.id === "steer during the text"), "the text-time steering row");
  await new Promise(resolve => setTimeout(resolve, 200));
  assert.equal(run.requests.length, 3, "Steering cut the text stream");
  assert.equal(run.requests[2].res.destroyed, false);
  run.requests[2].text("that ends here.");
  await run.wait(() => run.requests.length === 4, "the request after the text");
  assert.notEqual(positions(run.requests[3], "steer during the text").user, -1);
  assert.equal(positions(run.requests[3], "follow after the task").user, -1, "Follow-up arrived before the steering");
  run.requests[3].text("Handled the steering.");
  await run.wait(() => run.requests.length === 5, "the follow-up request");
  assert.notEqual(positions(run.requests[4], "follow after the task").user, -1);
  run.requests[4].text("Handled the follow-up.");
  await run.wait(() => run.events.some(event => event.type === "done" && event.action === "prompt"), "done");
  assert.deepEqual(run.events.filter(event => event.type === "error" || event.type === "queue_rejected"), []);
});

test("insert-after-tools waits for every tool call of a round", { timeout: 90000 }, async t => {
  const run = await startBridge(t);
  await run.wait(() => run.requests.length === 1, "the first model request");
  run.requests[0].tools([{ id: "first" }, { id: "second" }]);
  await run.started("first");
  run.input("native-steer", "steer during a two-tool round");
  await run.wait(() => run.queued().some(item => item.mode === "steering"), "the steering row");
  run.go("first");
  await run.started("second");
  await new Promise(resolve => setTimeout(resolve, 200));
  assert.equal(run.requests.length, 1, "Steering was sent before the second tool finished");
  run.go("second");
  await run.wait(() => run.requests.length === 2, "the next request");
  const next = positions(run.requests[1], "steer during a two-tool round");
  assert.deepEqual(next.tools.sort(), ["first", "second"]);
  assert.ok(next.user > next.lastTool);
  run.requests[1].text("Done.");
  await run.wait(() => run.events.some(event => event.type === "done" && event.action === "prompt"), "done");
  assert.deepEqual(run.events.filter(event => event.type === "error" || event.type === "queue_rejected"), []);
});

test("stop preserves empty image rows before a deferred vision prompt", { timeout: 90000 }, async t => {
  const run = await startBridge(t);
  await run.wait(() => run.requests.length === 1, "the first model request");
  run.requests[0].partial("Working");
  const first = "Path only\n\n附件（用户提供的路径；按需使用原生工具读取）：\n- image: first.png";
  const second = first.replace("first.png", "second.png");
  const image = {type:"image", data:"c2Vjb25k", mimeType:"image/png"};
  run.input("follow-up", first);
  run.send({type:"follow-up", text:second, model:"vision", images:[image], messageId:"vision-row"});
  await run.wait(() => run.queued().length === 2, "both messages queued");
  run.send({type:"abort"});
  await run.wait(() => run.events.some(event => event.type === "queue_returned"), "queue returned");
  const returned = run.events.find(event => event.type === "queue_returned");
  assert.deepEqual(returned.followUp, [first, second]);
  assert.deepEqual(returned.imagesByMessage, [[], [image]]);
});

test("send-now stops the text stream and goes next", { timeout: 90000 }, async t => {
  const run = await startBridge(t);
  await run.wait(() => run.requests.length === 1, "the first model request");
  run.requests[0].partial("A long answer that keeps going ");
  await run.wait(() => run.events.some(event => event.type === "delta"), "the text stream");
  run.input("steer", "send this now");
  await run.wait(() => run.requests.length === 2, "the interrupting request");
  assert.equal(run.requests[0].res.destroyed, true);
  assert.notEqual(positions(run.requests[1], "send this now").user, -1);
  run.requests[1].text("Handled now.");
  await run.wait(() => run.events.some(event => event.type === "done" && event.action === "prompt"), "done");
  assert.deepEqual(run.events.filter(event => event.type === "error" || event.type === "queue_rejected"), []);
});

test("QuoteMem follows actual delivery, not submission or tool-call context rebuilds", { timeout: 60000 }, async t => {
  const run = await startBridge(t, { memory: true });
  await run.wait(() => run.requests.length === 1, "initial question");
  run.input("follow-up", "discard");
  run.input("follow-up", "2");
  run.input("native-steer", "1");
  await run.wait(() => run.queued().length === 3, "queued choices");
  assert.ok(!JSON.stringify(run.queued()).includes("hooks.mjs"));
  run.send({ type: "delete-queue", id: "discard" });
  await run.wait(() => run.queued().length === 2, "deleted choice");
  run.requests[0].text("first answer");
  await run.wait(() => run.requests.length === 2, "steered choice");
  run.requests[1].text("second answer");
  await run.wait(() => run.requests.length === 3, "follow-up choice");
  run.requests[2].text("third answer");
  await run.wait(() => run.events.some(e => e.type === "done" && e.action === "prompt"), "done");
  const inputs = ["Run the fixture task", "1", "2"];
  const receipts = run.events.filter(e => e.type === "quotemem_injected");
  assert.deepEqual(receipts.map(e => e.context), inputs.map(text => "receipt:" + text));
  assert.deepEqual(receipts.map(e => e.timestamp), run.events.filter(e => e.type === "user_start").map(e => e.timestamp));
  for (const [i, req] of run.requests.entries()) {
    const notes = req.body.messages.filter(m => JSON.stringify(m.content).includes("receipt:"));
    assert.equal(notes.length, 1);
    assert.ok(JSON.stringify(notes[0].content).includes("receipt:" + inputs[i]));
  }
  const rows = readFileSync(join(run.dir, "turns.jsonl"), "utf8").trim().split("\n").map(JSON.parse);
  assert.deepEqual(rows.map(r => r.prompt ?? r.reply), [inputs[0], "first answer", "1", "second answer", "2", "third answer"]);
  assert.equal(new Set(rows.map(r => r.turn)).size, 3);
  for (const i of [0, 2, 4]) assert.equal(rows[i].turn, rows[i + 1].turn);
});
