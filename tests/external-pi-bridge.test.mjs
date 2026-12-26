import test from "node:test";
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { createInterface } from "node:readline";
import { chmodSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const extBridge = fileURLToPath(new URL("../runtime/external-pi-bridge.mjs", import.meta.url));

function makeFakeExternalPi(t, scriptBody) {
  const root = mkdtempSync(join(tmpdir(), "umeko-ext-558-"));
  const fakeCli = join(root, "fake-pi.mjs");
  const wrapper = join(root, process.platform === "win32" ? "fake-pi.cmd" : "fake-pi.sh");
  writeFileSync(fakeCli, scriptBody, "utf8");
  if (process.platform === "win32") {
    writeFileSync(wrapper, `@echo off\r\n"${process.execPath}" "${fakeCli}" %*\r\n`, "utf8");
  } else {
    writeFileSync(wrapper, `#!/usr/bin/env sh\nexec "${process.execPath}" "${fakeCli}" "$@"\n`, "utf8");
    chmodSync(wrapper, 0o755);
  }
  const child = spawn(process.execPath, [extBridge], {
    cwd: tmpdir(),
    windowsHide: true,
    stdio: ["pipe", "pipe", "pipe"],
  });
  let stderr = "";
  child.stderr.on("data", chunk => { stderr = (stderr + chunk).slice(-2000); });
  const events = [];
  const rl = createInterface({ input: child.stdout });
  const waiters = [];
  rl.on("line", line => {
    const trimmed = line.trim();
    if (!trimmed.startsWith("{")) return;
    const evt = JSON.parse(trimmed);
    events.push(evt);
    for (let i = waiters.length - 1; i >= 0; i--) {
      if (waiters[i].predicate(evt, events.length - 1)) {
        const w = waiters.splice(i, 1)[0];
        clearTimeout(w.timer);
        w.resolve(evt);
      }
    }
  });
  const send = data => child.stdin.write(JSON.stringify(data) + "\n");
  const wait = (predicate, label, timeoutMs = 10000) => {
    const existing = events.find(predicate);
    if (existing) return Promise.resolve(existing);
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        const idx = waiters.findIndex(w => w.resolve === resolve);
        if (idx >= 0) waiters.splice(idx, 1);
        reject(new Error(`Timed out waiting for ${label}: ${JSON.stringify(events.slice(-8))} ${stderr}`));
      }, timeoutMs);
      waiters.push({ predicate, resolve, timer });
    });
  };
  t.after(async () => {
    if (child.exitCode === null) {
      send({ type: "shutdown" });
      await Promise.race([once(child, "exit"), new Promise(r => setTimeout(r, 2000))]);
      if (child.exitCode === null) child.kill();
    }
    rmSync(root, { recursive: true, force: true, maxRetries: 20, retryDelay: 50 });
  });
  return { root, wrapper, send, wait, events };
}

test("external-pi-bridge emits done immediately on agent_end and guards slow get_state against mid-Turn-2 stale done", { timeout: 30000 }, async t => {
  const { root, wrapper, send, wait, events } = makeFakeExternalPi(t, `
import { createInterface } from "node:readline";
let getStateCalls = 0;
let turnCount = 0;
const rl = createInterface({ input: process.stdin, crlfDelay: Infinity });
rl.on("line", line => {
  const cmd = JSON.parse(line);
  if (cmd.type === "get_state") {
    getStateCalls += 1;
    const delay = getStateCalls === 1 ? 0 : getStateCalls === 2 ? 450 : 0;
    setTimeout(() => {
      console.log(JSON.stringify({
        type: "response", id: cmd.id, command: "get_state", success: true,
        data: { sessionId: "ext-race-1", sessionFile: "race.jsonl", sessionName: "State " + getStateCalls, model: { provider: "ext", id: "m1" }, thinkingLevel: "off" }
      }));
    }, delay);
  } else if (cmd.type === "get_available_models") {
    console.log(JSON.stringify({ type: "response", id: cmd.id, command: "get_available_models", success: true, data: [{ provider: "ext", id: "m1", name: "m1", input: ["text"] }] }));
  } else if (cmd.type === "get_available_thinking_levels") {
    console.log(JSON.stringify({ type: "response", id: cmd.id, command: "get_available_thinking_levels", success: true, data: ["off"] }));
  } else if (cmd.type === "prompt") {
    turnCount += 1;
    const current = turnCount;
    console.log(JSON.stringify({ type: "response", id: cmd.id, command: "prompt", success: true, data: {} }));
    console.log(JSON.stringify({ type: "agent_start" }));
    console.log(JSON.stringify({ type: "message_start", message: { role: "user", content: cmd.message } }));
    console.log(JSON.stringify({ type: "message_start", message: { role: "assistant", content: "" } }));
    const finishDelay = current === 1 ? 20 : 700;
    setTimeout(() => {
      console.log(JSON.stringify({ type: "message_end", message: { role: "assistant", content: "reply-" + current, stopReason: "stop" } }));
      console.log(JSON.stringify({ type: "agent_end" }));
    }, finishDelay);
  }
});
rl.on("close", () => process.exit(0));
`);

  send({ type: "warm", externalPiPath: wrapper, workspace: root, defaultCwd: root, dataDir: root });
  await wait(e => e.type === "done" && e.action === "warm", "warm done");

  const t0 = Date.now();
  send({ type: "prompt", text: "turn 1" });
  const done1 = await wait((e, i) => e.type === "done" && e.action === "prompt" && i > 0, "turn 1 done");
  const elapsed1 = Date.now() - t0;
  assert.ok(elapsed1 < 350, `Turn 1 done waited ${elapsed1}ms on slow get_state`);
  const afterDone1 = events.indexOf(done1);

  // Immediately start Turn 2 while Turn 1's 450ms get_state is still in-flight!
  send({ type: "prompt", text: "turn 2" });
  await wait((e, i) => i > afterDone1 && e.type === "user_start" && e.text === "turn 2", "turn 2 started");

  // Wait past Turn 1's 450ms get_state completion, before Turn 2's 700ms completion.
  await new Promise(resolve => setTimeout(resolve, 520));
  const midTurn2Done = events.slice(afterDone1 + 1).filter(e => e.type === "done");
  assert.deepEqual(midTurn2Done, [], "Slow Turn 1 get_state must never emit a stale done mid-Turn-2");

  const done2 = await wait((e, i) => i > afterDone1 && e.type === "done" && e.action === "prompt", "turn 2 done");
  assert.equal(done2.action, "prompt");
  assert.ok(events.slice(afterDone1 + 1).some(e => e.type === "message" && e.text === "reply-2"));
});

test("external-pi-bridge steer sends abort before prompt, emits synthetic queue, and emits queue_rejected on error", { timeout: 30000 }, async t => {
  const { root, wrapper, send, wait, events } = makeFakeExternalPi(t, `
import { createInterface } from "node:readline";
const log = [];
let activeTimer = null;
const rl = createInterface({ input: process.stdin, crlfDelay: Infinity });
rl.on("line", line => {
  const cmd = JSON.parse(line);
  if (cmd.type === "get_state") {
    console.log(JSON.stringify({ type: "response", id: cmd.id, command: "get_state", success: true, data: { sessionId: "ext-steer-1", sessionFile: "steer.jsonl", sessionName: "Steer", model: { provider: "ext", id: "m1" }, thinkingLevel: "off" } }));
  } else if (cmd.type === "get_available_models") {
    console.log(JSON.stringify({ type: "response", id: cmd.id, command: "get_available_models", success: true, data: [{ provider: "ext", id: "m1", name: "m1", input: ["text"] }] }));
  } else if (cmd.type === "get_available_thinking_levels") {
    console.log(JSON.stringify({ type: "response", id: cmd.id, command: "get_available_thinking_levels", success: true, data: ["off"] }));
  } else if (cmd.type === "abort") {
    log.push("abort");
    if (activeTimer) { clearTimeout(activeTimer); activeTimer = null; }
    console.log(JSON.stringify({ type: "response", id: cmd.id, command: "abort", success: true, data: {} }));
    console.log(JSON.stringify({ type: "agent_end" }));
  } else if (cmd.type === "prompt") {
    if (cmd.message === "REJECT_ME") {
      console.log(JSON.stringify({ type: "response", id: cmd.id, command: "prompt", success: false, error: "queue full" }));
      return;
    }
    log.push("prompt:" + (cmd.streamingBehavior || "normal") + ":" + cmd.message);
    console.log(JSON.stringify({ type: "response", id: cmd.id, command: "prompt", success: true, data: {} }));
    if (cmd.streamingBehavior) return;
    console.log(JSON.stringify({ type: "agent_start" }));
    console.log(JSON.stringify({ type: "message_start", message: { role: "user", content: cmd.message } }));
    console.log(JSON.stringify({ type: "message_start", message: { role: "assistant", content: "" } }));
    if (cmd.message === "long-turn") {
      activeTimer = setTimeout(() => {
        console.log(JSON.stringify({ type: "message_end", message: { role: "assistant", content: "never", stopReason: "stop" } }));
        console.log(JSON.stringify({ type: "agent_end" }));
      }, 8000);
    } else {
      setTimeout(() => {
        console.log(JSON.stringify({ type: "message_end", message: { role: "assistant", content: "log=" + log.join("|"), stopReason: "stop" } }));
        console.log(JSON.stringify({ type: "agent_end" }));
      }, 30);
    }
  }
});
rl.on("close", () => process.exit(0));
`);

  send({ type: "warm", externalPiPath: wrapper, workspace: root, defaultCwd: root, dataDir: root });
  await wait(e => e.type === "done" && e.action === "warm", "warm done");
  const afterWarm = events.length;

  // Start a long turn.
  send({ type: "prompt", text: "long-turn" });
  await wait((e, i) => i >= afterWarm && e.type === "assistant_start", "long-turn started");

  // Follow-up should emit synthetic queue update.
  send({ type: "follow-up", text: "queued-later", messageId: "fu-1" });
  const queued = await wait((e, i) => i >= afterWarm && e.type === "queue" && e.followUp?.includes("queued-later"), "synthetic follow-up queue");
  assert.equal(queued.items[0].id, "fu-1");
  assert.equal(queued.items[0].mode, "followUp");

  // Rejected follow-up must emit queue_rejected (not notice) so draft is restored!
  send({ type: "follow-up", text: "REJECT_ME", messageId: "fu-bad" });
  const rejected = await wait((e, i) => i >= afterWarm && e.type === "queue_rejected" && e.messageId === "fu-bad", "queue_rejected");
  assert.equal(rejected.text, "REJECT_ME");
  assert.match(rejected.message, /queue full/);

  // Steer (sendNow) must send abort BEFORE prompt, suppress abort's agent_end, and finish cleanly.
  const beforeSteer = events.length;
  send({ type: "steer", text: "urgent-now", messageId: "st-1" });
  const reply = await wait((e, i) => i >= beforeSteer && e.type === "message" && e.text.includes("urgent-now"), "steered reply");
  assert.match(reply.text, /abort\|prompt:normal:urgent-now/);
  const doneEvents = events.slice(beforeSteer).filter(e => e.type === "done");
  if (!doneEvents.length) {
    await wait((e, i) => i >= beforeSteer && e.type === "done", "final done");
  }
  const allDonesAfterSteer = events.slice(beforeSteer).filter(e => e.type === "done");
  assert.equal(allDonesAfterSteer.length, 1, "Abort during steer must not emit an extra premature done");
});

test("external-pi-bridge supports edit/delete/steer-queued/promote-queue, steer re-queues remaining, and handles disposition started/handled", { timeout: 30000 }, async t => {
  const { root, wrapper, send, wait, events } = makeFakeExternalPi(t, `
import { createInterface } from "node:readline";
const rpcLog = [];
let activeTimer = null;
const rl = createInterface({ input: process.stdin, crlfDelay: Infinity });
rl.on("line", line => {
  const cmd = JSON.parse(line);
  if (cmd.type === "get_state") {
    console.log(JSON.stringify({ type: "response", id: cmd.id, command: "get_state", success: true, data: { sessionId: "ext-q-1", sessionFile: "q.jsonl", sessionName: "Queue", model: { provider: "ext", id: "m1" }, thinkingLevel: "off" } }));
  } else if (cmd.type === "get_available_models") {
    console.log(JSON.stringify({ type: "response", id: cmd.id, command: "get_available_models", success: true, data: [{ provider: "ext", id: "m1", name: "m1", input: ["text"] }] }));
  } else if (cmd.type === "get_available_thinking_levels") {
    console.log(JSON.stringify({ type: "response", id: cmd.id, command: "get_available_thinking_levels", success: true, data: ["off"] }));
  } else if (cmd.type === "clear_queue") {
    rpcLog.push("clear_queue");
    console.log(JSON.stringify({ type: "response", id: cmd.id, command: "clear_queue", success: true, data: { steering: [], followUp: [] } }));
  } else if (cmd.type === "abort") {
    rpcLog.push("abort");
    if (activeTimer) { clearTimeout(activeTimer); activeTimer = null; }
    console.log(JSON.stringify({ type: "response", id: cmd.id, command: "abort", success: true, data: {} }));
    console.log(JSON.stringify({ type: "agent_end" }));
  } else if (cmd.type === "prompt") {
    rpcLog.push("prompt:" + (cmd.streamingBehavior || "normal") + ":" + cmd.message);
    if (cmd.message === "/instant-cmd") {
      console.log(JSON.stringify({ type: "response", id: cmd.id, command: "prompt", success: true, data: { disposition: "handled" } }));
      return;
    }
    if (cmd.message === "started-immediately") {
      console.log(JSON.stringify({ type: "response", id: cmd.id, command: "prompt", success: true, data: { disposition: "started" } }));
      return;
    }
    if (cmd.streamingBehavior) {
      console.log(JSON.stringify({ type: "response", id: cmd.id, command: "prompt", success: true, data: { disposition: "queued" } }));
      return;
    }
    console.log(JSON.stringify({ type: "response", id: cmd.id, command: "prompt", success: true, data: { disposition: "started" } }));
    console.log(JSON.stringify({ type: "agent_start" }));
    console.log(JSON.stringify({ type: "message_start", message: { role: "user", content: cmd.message } }));
    console.log(JSON.stringify({ type: "message_start", message: { role: "assistant", content: "" } }));
    if (cmd.message === "long-base") {
      activeTimer = setTimeout(() => {
        console.log(JSON.stringify({ type: "message_end", message: { role: "assistant", content: "base-done", stopReason: "stop" } }));
        console.log(JSON.stringify({ type: "agent_end" }));
      }, 8000);
    } else {
      setTimeout(() => {
        console.log(JSON.stringify({ type: "message_end", message: { role: "assistant", content: "log=" + rpcLog.join("|"), stopReason: "stop" } }));
        console.log(JSON.stringify({ type: "agent_end" }));
      }, 80);
    }
  }
});
rl.on("close", () => process.exit(0));
`);

  send({ type: "warm", externalPiPath: wrapper, workspace: root, defaultCwd: root, dataDir: root });
  await wait(e => e.type === "done" && e.action === "warm", "warm done");

  // 1. disposition === "handled" must immediately emit done without hanging in running!
  const beforeCmd = events.length;
  send({ type: "prompt", text: "/instant-cmd" });
  const cmdDone = await wait((e, i) => i >= beforeCmd && e.type === "done" && e.action === "prompt", "handled slash command done");
  assert.equal(cmdDone.action, "prompt");

  // 2. Queue 3 items while long-base runs, then test edit-queue, delete-queue, and disposition="started" (no phantom chip!).
  const beforeRun = events.length;
  send({ type: "prompt", text: "long-base" });
  await wait((e, i) => i >= beforeRun && e.type === "assistant_start", "long-base running");

  send({ type: "follow-up", text: "started-immediately", messageId: "no-phantom" });
  send({ type: "follow-up", text: "item-1", messageId: "q1" });
  send({ type: "follow-up", text: "item-2", messageId: "q2" });
  send({ type: "native-steer", text: "item-3", messageId: "q3" });
  const qThree = await wait((e, i) => i >= beforeRun && e.type === "queue" && e.items?.length === 3, "3 queued items");
  assert.deepEqual(qThree.items.map(x => x.id), ["q1", "q2", "q3"]);

  // Edit q1 -> emits queue_edited and keeps q2, q3 queued.
  const beforeEdit = events.length;
  send({ type: "edit-queue", id: "q1" });
  const edited = await wait((e, i) => i >= beforeEdit && e.type === "queue_edited", "queue_edited");
  assert.equal(edited.text, "item-1");
  const afterEditQ = await wait((e, i) => i >= beforeEdit && e.type === "queue" && e.items?.length === 2, "2 items after edit");
  assert.deepEqual(afterEditQ.items.map(x => x.id), ["q2", "q3"]);

  // Delete q2 -> keeps only q3.
  const beforeDel = events.length;
  send({ type: "delete-queue", id: "q2" });
  const afterDelQ = await wait((e, i) => i >= beforeDel && e.type === "queue" && e.items?.length === 1 && e.items[0].id === "q3", "1 item after delete");
  assert.equal(afterDelQ.items[0].text, "item-3");

  // Steer with another item while q3 is queued -> clears queue, aborts, sends steer, re-queues q3, then finishes cleanly!
  const beforeSteer = events.length;
  send({ type: "steer", text: "priority-cut", messageId: "p-cut" });
  await wait((e, i) => i >= beforeSteer && e.type === "queue" && e.items?.some(x => x.id === "q3"), "q3 re-queued after steer");
  const reply = await wait((e, i) => i >= beforeSteer && e.type === "message" && e.text.includes("priority-cut"), "priority-cut reply");
  assert.match(reply.text, /clear_queue\|abort\|prompt:normal:priority-cut/);
  await wait((e, i) => i >= beforeSteer && e.type === "done", "priority-cut done");
});
