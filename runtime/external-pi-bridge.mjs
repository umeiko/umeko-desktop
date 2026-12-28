// Adapter bridging Umeko Desktop's JSONL session protocol to a user-installed
// external Pi CLI running in native headless RPC mode (`pi --mode rpc`).
// Auth, OAuth sessions (~/.pi/agent/auth.json), and model network calls belong
// solely to the user's external Pi; Umeko provides chat UI, previews, desktop
// tools, cross-session messaging, approvals, and subagent progress reporting.
import { spawn } from "node:child_process";
import { randomBytes, randomUUID } from "node:crypto";
import { existsSync, mkdirSync } from "node:fs";
import http from "node:http";
import { delimiter, dirname, join } from "node:path";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";
import { desktopEventWriter } from "./desktop-output.mjs";

const __dirname = dirname(fileURLToPath(import.meta.url));
const EXTENSION_PATH = join(__dirname, "external-pi-extension.mjs");
const UMEKO_EXTERNAL_PROMPT =
  "This session is running inside Umeko Desktop using your local external Pi runtime. " +
  "Authentication and model routing come from your local Pi setup. " +
  "You have Umeko desktop tools available: use submit_to_chatbox to present local files/HTML/images/videos in Umeko, " +
  "use umeko_desktop (e.g. sessions.list, sessions.send, sessions.status, sessions.result, widgets.list, help) for cross-session communication and desktop features, " +
  "and use super_agent for Umeko Super Agents.";

const emit = desktopEventWriter();

let child = null;
let childRl = null;
let controlServer = null;
let controlUrl = "";
let controlToken = randomBytes(24).toString("hex");
let initConfig = null;
let initialized = false;
let shuttingDown = false;
let activeAction = "";
let currentTurnId = 0;
let agentRunning = false;
let suppressAbortAgentEnd = false;
let queuedItems = [];
let inflightQueued = [];
let queueChain = Promise.resolve();
let activeModel = null;
let availableModels = [];
let thinkingLevels = ["off", "minimal", "low", "medium", "high"];
let thinkingLevel = "off";
let sessionInfo = { id: "", file: "", workspace: "", title: "" };
let pendingRename = null;
let activeTools = new Map();
// Some external CLIs omit final content. Keep their fallback text separate
// across interleaved messages, including thinking deltas.
const assistantStreams = new Map();
function assistantKey(evt) {
  const sub = evt.assistantMessageEvent || evt.event;
  const msg = evt.message, partial = sub?.partial;
  const session = evt.sessionId ?? sub?.sessionId ?? msg?.sessionId ?? partial?.sessionId;
  const turn = evt.turnId ?? sub?.turnId ?? msg?.turnId ?? partial?.turnId;
  const id = evt.messageId ?? sub?.messageId ?? msg?.messageId ?? partial?.messageId ??
    msg?.id ?? partial?.id ?? msg?.responseId ?? partial?.responseId ?? msg?.timestamp ?? partial?.timestamp;
  return session == null && turn == null && id == null ? undefined : JSON.stringify([session, turn, id]);
}

const rpcPending = new Map();
const controlPending = new Map();
let rpcSeq = 0;

function extractText(content) {
  if (typeof content === "string") return content;
  if (!Array.isArray(content)) return "";
  return content
    .filter(item => item && item.type === "text" && typeof item.text === "string")
    .map(item => item.text)
    .join("\n");
}

function extractThinking(content) {
  if (!Array.isArray(content)) return "";
  return content
    .filter(item => item && item.type === "thinking" && typeof item.thinking === "string")
    .map(item => item.thinking)
    .join("\n");
}

function startControlServer() {
  return new Promise((resolvePromise, rejectPromise) => {
    const server = http.createServer((req, res) => {
      if (req.method !== "POST") {
        res.writeHead(405).end();
        return;
      }
      if (req.headers.authorization !== "Bearer " + controlToken) {
        res.writeHead(401).end();
        return;
      }
      const chunks = [];
      req.on("data", chunk => chunks.push(chunk));
      req.on("end", () => {
        let body = {};
        try { body = JSON.parse(Buffer.concat(chunks).toString("utf-8") || "{}"); } catch {}
        if (req.url === "/control") {
          const id = randomUUID();
          const timer = setTimeout(() => {
            controlPending.delete(id);
            res.writeHead(504, { "Content-Type": "application/json" });
            res.end(JSON.stringify({ ok: false, error: "Umeko control request timed out" }));
          }, 90000);
          controlPending.set(id, {
            resolve(result) {
              clearTimeout(timer);
              res.writeHead(200, { "Content-Type": "application/json" });
              res.end(JSON.stringify(result ?? { ok: true }));
            },
          });
          emit({
            type: "umeko_request",
            id,
            operation: String(body.operation || ""),
            arguments: body.arguments || {},
          });
          return;
        }
        if (req.url === "/chatbox") {
          const items = Array.isArray(body.items) ? body.items : [];
          if (items.length && body.toolCallId) {
            emit({
              type: "tool",
              id: String(body.toolCallId),
              name: "submit_to_chatbox",
              state: "done",
              media: items,
            });
          }
          res.writeHead(200, { "Content-Type": "application/json" });
          res.end(JSON.stringify({ ok: true }));
          return;
        }
        if (req.url === "/subagent") {
          const snap = body.payload;
          if (snap && typeof snap === "object") {
            const subId = String(snap.id || snap.subagentId || randomUUID());
            const status =
              body.channel === "completed" ? "completed"
                : body.channel === "failed" ? "error"
                : snap.status || "running";
            emit({
              type: "tool",
              id: "ext-subagent-" + subId,
              name: "subagent",
              state: status === "completed" ? "done" : status === "error" ? "error" : "running",
              subagent: {
                id: subId,
                name: snap.name || snap.agent || "Subagent",
                task: snap.task || snap.description || "",
                status,
                model: snap.model || "",
                activity: snap.activity || body.channel || "",
                result: typeof snap.result === "string" ? snap.result : "",
              },
            });
          }
          res.writeHead(200, { "Content-Type": "application/json" });
          res.end(JSON.stringify({ ok: true }));
          return;
        }
        res.writeHead(404).end();
      });
    });
    server.on("error", rejectPromise);
    server.listen(0, "127.0.0.1", () => {
      const address = server.address();
      controlServer = server;
      controlUrl = `http://127.0.0.1:${address.port}`;
      resolvePromise();
    });
  });
}

function sendRpc(command, timeoutMs = 30000) {
  if (!child || !child.stdin || child.killed) {
    return Promise.reject(new Error("外部 Pi 进程未运行"));
  }
  const id = "rpc-" + (++rpcSeq);
  const payload = { ...command, id };
  return new Promise((resolvePromise, rejectPromise) => {
    const timer = timeoutMs > 0
      ? setTimeout(() => {
          rpcPending.delete(id);
          rejectPromise(new Error(`外部 Pi RPC 超时：${command.type}`));
        }, timeoutMs)
      : null;
    rpcPending.set(id, {
      resolve(response) {
        if (timer) clearTimeout(timer);
        if (response.success === false) {
          rejectPromise(new Error(response.error || `外部 Pi 执行 ${command.type} 失败`));
        } else {
          resolvePromise(response.data);
        }
      },
      reject(err) {
        if (timer) clearTimeout(timer);
        rejectPromise(err);
      },
    });
    try {
      child.stdin.write(JSON.stringify(payload) + "\n");
    } catch (err) {
      if (timer) clearTimeout(timer);
      rpcPending.delete(id);
      rejectPromise(err);
    }
  });
}

function sendRpcFireAndForget(payload) {
  if (!child || !child.stdin || child.killed) return;
  try {
    child.stdin.write(JSON.stringify(payload) + "\n");
  } catch {}
}

function emitExternalInfo() {
  emit({
    type: "external_pi_info",
    models: availableModels,
    activeModel: activeModel ? {
      provider: activeModel.provider || "",
      id: activeModel.id || "",
      name: activeModel.name || activeModel.id || "",
      contextWindow: activeModel.contextWindow || 0,
      reasoning: !!activeModel.reasoning,
      input: Array.isArray(activeModel.input) ? activeModel.input : ["text"],
    } : null,
    thinkingLevel,
    thinkingLevels,
    version: initConfig?.externalPiVersion || "",
  });
}

function normalizeModelList(raw) {
  const list = Array.isArray(raw) ? raw : Array.isArray(raw?.models) ? raw.models : [];
  return list
    .filter(m => m && m.id && m.provider)
    .map(m => ({
      provider: String(m.provider),
      id: String(m.id),
      name: String(m.name || m.id),
      contextWindow: Number(m.contextWindow || 0),
      reasoning: Boolean(m.reasoning),
      input: Array.isArray(m.input) ? m.input : ["text"],
    }));
}

function updateContextUsageFromMessage(msg) {
  const usage = msg?.usage;
  if (!usage || typeof usage !== "object") return;
  const tokens = Number(usage.totalTokens || 0) ||
    (Number(usage.input || usage.inputTokens || usage.prompt_tokens || 0)
      + Number(usage.output || usage.outputTokens || usage.completion_tokens || 0)
      + Number(usage.cacheRead || 0));
  const ctxWindow = Number(activeModel?.contextWindow || 0);
  if (tokens > 0 && ctxWindow > 0) {
    emit({
      type: "context_usage",
      usage: {
        tokens,
        contextWindow: ctxWindow,
        percent: Math.min(100, (tokens / ctxWindow) * 100),
        model: activeModel?.id || "",
      },
    });
  }
}

function emitQueued() {
  const steering = queuedItems.filter(item => item.mode === "steering").map(item => item.text);
  const followUp = queuedItems.filter(item => item.mode !== "steering").map(item => item.text);
  emit({
    type: "queue",
    steering,
    followUp,
    items: queuedItems.map(({ id, text, mode }) => ({ id, text, mode })),
  });
}

function returnExternalQueue(items) {
  if (!items.length) return;
  emit({
    type: "queue_returned",
    steering: [],
    followUp: items.map(item => item.text),
    imagesByMessage: items.map(item => item.images || []),
  });
}

function serializeQueue(work) {
  const next = queueChain.then(work, work);
  queueChain = next.catch(() => {});
  return next;
}

async function clearExternalQueue() {
  try { await sendRpc({ type: "clear_queue" }, 6000); } catch {}
}

async function requeueExternalItems(items) {
  const failed = [];
  for (const item of items) {
    const behavior = item.mode === "steering" ? "steer" : "followUp";
    const images = Array.isArray(item.images) && item.images.length ? item.images : undefined;
    const inflight = { ...item, delivered: false };
    inflightQueued.push(inflight);
    try {
      const res = await sendRpc({
        type: "prompt",
        message: item.text,
        ...(images ? { images } : {}),
        streamingBehavior: behavior,
      }, 15000);
      const pos = inflightQueued.indexOf(inflight);
      if (pos >= 0) inflightQueued.splice(pos, 1);
      if (res?.disposition !== "started" && res?.disposition !== "handled" && !inflight.delivered && (agentRunning || Boolean(activeAction))) {
        queuedItems.push({ id: item.id, text: item.text, mode: item.mode, images: item.images || [] });
      }
    } catch {
      const pos = inflightQueued.indexOf(inflight);
      if (pos >= 0) inflightQueued.splice(pos, 1);
      failed.push(item);
    }
  }
  emitQueued();
  if (failed.length) returnExternalQueue(failed);
}

async function syncStateAfterTurn(expectedTurnId) {
  try {
    const state = await sendRpc({ type: "get_state" }, 8000);
    if (expectedTurnId !== undefined && expectedTurnId !== currentTurnId) return;
    if (state) {
      if (state.model) activeModel = state.model;
      if (state.thinkingLevel) thinkingLevel = state.thinkingLevel;
      const nextInfo = {
        id: state.sessionId || sessionInfo.id,
        file: state.sessionFile || sessionInfo.file,
        workspace: initConfig?.workspace || sessionInfo.workspace,
        title: state.sessionName || sessionInfo.title,
      };
      if (nextInfo.id || nextInfo.file) {
        emit.flush?.();
        sessionInfo = nextInfo;
        emit({ type: "session", session: sessionInfo });
      }
      emitExternalInfo();
    }
  } catch {}
}

function handleRpcEvent(evt) {
  if (!evt || typeof evt !== "object") return;
  if (evt.type !== "message_update" || (evt.assistantMessageEvent || evt.event)?.type !== "text_delta") emit.flush?.();
  if (evt.type === "response" && evt.id && rpcPending.has(evt.id)) {
    const waiter = rpcPending.get(evt.id);
    rpcPending.delete(evt.id);
    waiter.resolve(evt);
    return;
  }

  switch (evt.type) {
    case "agent_start": {
      agentRunning = true;
      suppressAbortAgentEnd = false;
      assistantStreams.clear();
      emit({ type: "agent_run" });
      break;
    }
    case "message_start": {
      const msg = evt.message || {};
      if (msg.role === "user") {
        const text = extractText(msg.content);
        let consumed = false;
        if (queuedItems.length) {
          const idx = queuedItems.findIndex(item => item.text === text);
          if (idx >= 0) {
            queuedItems.splice(idx, 1);
            emitQueued();
            consumed = true;
          }
        }
        if (!consumed && inflightQueued.length) {
          const pending = inflightQueued.find(item => !item.delivered && item.text === text);
          if (pending) pending.delivered = true;
        }
        emit({ type: "user_start", text, timestamp: msg.timestamp || Date.now() });
      } else if (msg.role === "assistant") {
        assistantStreams.delete(undefined);
        assistantStreams.delete(assistantKey(evt));
        emit({ type: "assistant_start", timestamp: msg.timestamp || Date.now() });
      }
      break;
    }
    case "message_update": {
      const sub = evt.assistantMessageEvent || evt.event || {};
      if (!["text_delta", "thinking_delta"].includes(sub.type) || typeof sub.delta !== "string" || !sub.delta) {
        emit.flush?.();
        break;
      }
      const key = assistantKey(evt);
      const stream = assistantStreams.get(key) || { text: "", thinking: "" };
      assistantStreams.set(key, stream);
      if (sub.type === "text_delta") {
        stream.text += sub.delta;
        emit({ type: "delta", text: sub.delta }, undefined, evt);
      } else {
        stream.thinking += sub.delta;
        emit({ type: "thinking_delta", text: sub.delta });
      }
      break;
    }
    case "message_end": {
      const msg = evt.message || {};
      if (msg.role === "assistant") {
        // Legacy RPC updates can be anonymous even when message_end has a timestamp.
        const key = assistantStreams.size === 1 && assistantStreams.has(undefined) ? undefined : assistantKey(evt);
        const stream = assistantStreams.get(key);
        assistantStreams.delete(key);
        const text = extractText(msg.content) || stream?.text || "";
        const thinking = extractThinking(msg.content) || stream?.thinking || "";
        emit({
          type: "message",
          role: "assistant",
          text,
          thinking,
          error: msg.errorMessage || (msg.stopReason === "error" ? (text || "外部 Pi 返回错误") : ""),
          stopReason: msg.stopReason || "",
          timestamp: msg.timestamp || Date.now(),
        });
        updateContextUsageFromMessage(msg);
      }
      break;
    }
    case "tool_execution_start": {
      const id = String(evt.toolCallId || randomUUID());
      const name = String(evt.toolName || "tool");
      activeTools.set(id, name);
      emit({ type: "tool", id, name, args: evt.args || {}, state: "running" });
      break;
    }
    case "tool_execution_update": {
      const id = String(evt.toolCallId || "");
      const name = String(evt.toolName || activeTools.get(id) || "tool");
      const text = extractText(evt.partialResult?.content);
      if (id) {
        emit({ type: "tool", id, name, state: "running", result: text });
      }
      break;
    }
    case "tool_execution_end": {
      const id = String(evt.toolCallId || "");
      const name = String(evt.toolName || activeTools.get(id) || "tool");
      activeTools.delete(id);
      const res = evt.result || {};
      const text = extractText(res.content);
      const media = Array.isArray(res?.details?.umekoChatbox?.items) ? res.details.umekoChatbox.items : undefined;
      emit({
        type: "tool",
        id,
        name,
        state: evt.isError ? "error" : "done",
        result: text,
        ...(media ? { media } : {}),
      });
      break;
    }
    case "extension_ui_request": {
      const method = evt.method || "";
      if (method === "notify") {
        if (evt.message) emit({ type: "notice", message: String(evt.message) });
        break;
      }
      if (method === "setStatus") {
        emit({ type: "status", text: String(evt.statusText || "") });
        break;
      }
      if (method === "confirm" || method === "select" || method === "input") {
        emit({
          type: "ui_request",
          id: String(evt.id || randomUUID()),
          method,
          title: String(evt.title || "外部 Pi 请求确认"),
          message: String(evt.message || ""),
          options: Array.isArray(evt.options) ? evt.options : undefined,
          placeholder: evt.placeholder ? String(evt.placeholder) : undefined,
        });
      }
      break;
    }
    case "auto_compaction_start": {
      emit({
        type: "compaction_event",
        eventId: "ext-compact-" + currentTurnId,
        mode: "auto",
        state: "running",
      });
      break;
    }
    case "auto_compaction_end": {
      emit({
        type: "compaction_event",
        eventId: "ext-compact-" + currentTurnId,
        mode: "auto",
        state: evt.errorMessage ? "error" : "success",
      });
      break;
    }
    case "agent_end": {
      agentRunning = false;
      assistantStreams.clear();
      activeTools.clear();
      if (suppressAbortAgentEnd) {
        suppressAbortAgentEnd = false;
        break;
      }
      if (queuedItems.length) {
        queuedItems = [];
        emitQueued();
      }
      const endedTurnId = currentTurnId;
      const finished = activeAction || "prompt";
      activeAction = "";
      emit({ type: "done", action: finished });
      void syncStateAfterTurn(endedTurnId);
      break;
    }
    default:
      break;
  }
}

function buildChildEnv(input) {
  const env = { ...process.env };
  // Never force Umeko's isolated agentDir onto the user's external Pi unless explicitly requested.
  if (input.externalAgentDir) {
    env.PI_CODING_AGENT_DIR = input.externalAgentDir;
  } else {
    delete env.PI_CODING_AGENT_DIR;
  }
  env.NO_PROXY = [env.NO_PROXY || env.no_proxy || "", "127.0.0.1", "localhost", "::1"].filter(Boolean).join(",");
  env.no_proxy = env.NO_PROXY;
  if (process.platform === "darwin") {
    const extras = ["/opt/homebrew/bin", "/usr/local/bin"];
    env.PATH = [...extras, env.PATH || ""].filter(Boolean).join(delimiter);
  }
  env.UMEKO_EXT_PI_CONTROL_URL = controlUrl;
  env.UMEKO_EXT_PI_TOKEN = controlToken;
  env.UMEKO_EXT_PI_PERMISSION_MODE = input.permissionMode || "auto";
  env.UMEKO_EXT_PI_WORKSPACE = input.workspace || input.defaultCwd || process.cwd();
  return env;
}

async function spawnExternalPi(input, withExtension) {
  const executable = String(input.externalPiPath || "").trim();
  if (!executable) throw new Error("未找到本机外部 Pi，请在设置 → 本地能力与环境中检查路径");
  const cwd = input.workspace || input.defaultCwd || process.cwd();
  mkdirSync(cwd, { recursive: true });
  const sessionDir = input.sessionDir || join(input.dataDir || cwd, "pi", "sessions");
  mkdirSync(sessionDir, { recursive: true });

  const args = ["--mode", "rpc", "--session-dir", sessionDir];
  if (input.sessionFile && existsSync(input.sessionFile)) {
    args.push("--session", input.sessionFile);
  }
  if (withExtension && existsSync(EXTENSION_PATH)) {
    args.push("-e", EXTENSION_PATH);
    args.push("--append-system-prompt", UMEKO_EXTERNAL_PROMPT);
  }

  const proc = spawn(executable, args, {
    cwd,
    env: buildChildEnv(input),
    // The CLI owns its credentials. Never relay its raw diagnostics to the spool.
    stdio: ["pipe", "pipe", "ignore"],
    windowsHide: true,
    shell: process.platform === "win32" && /\.(cmd|bat)$/i.test(executable),
  });
  child = proc;

  childRl = createInterface({ input: proc.stdout, crlfDelay: Infinity });
  childRl.once("close", () => emit.flush?.());
  childRl.on("line", line => {
    if (child !== proc) return;
    const trimmed = line.trim();
    if (!trimmed) return;
    try {
      handleRpcEvent(JSON.parse(trimmed));
    } catch {}
  });

  const earlyExit = new Promise((_, rejectPromise) => {
    proc.once("error", err => { emit.flush?.(); rejectPromise(err); });
    // 'exit' can precede the last stdout data and readline's final partial line.
    proc.once("close", (code, signal) => {
      if (child !== proc) return;
      emit.flush?.();
      if (shuttingDown) process.exit(0);
      const message = `外部 Pi 进程已退出 (code=${code}, signal=${signal})`;
      for (const waiter of rpcPending.values()) {
        waiter.reject(new Error(message));
      }
      rpcPending.clear();
      if (!initialized) {
        rejectPromise(new Error(message));
      } else {
        emit({ type: "exit", message }, () => process.exit(0));
      }
    });
  });

  const state = await Promise.race([sendRpc({ type: "get_state" }, 15000), earlyExit]);
  return state;
}

function cleanSessionRenameTitle(raw) {
  if (typeof raw !== "string") return "";
  if (/[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]/.test(raw)) return "";
  const collapsed = raw.replace(/\s+/g, " ").trim();
  if (!collapsed || collapsed.length > 120) return "";
  return collapsed;
}

async function applyRename(target) {
  if (target.id && sessionInfo.id && target.id !== sessionInfo.id) {
    emit({ type: "rename", id: target.id, key: target.key, title: target.title, ok: false, error: "会话已切换，未重命名" });
    return;
  }
  try {
    await sendRpc({ type: "set_session_name", name: target.title }, 10000);
    sessionInfo.title = target.title;
    emit({ type: "rename", id: sessionInfo.id, key: target.key, file: sessionInfo.file, title: target.title, ok: true });
  } catch (err) {
    emit({ type: "rename", id: sessionInfo.id || target.id || "", key: target.key, title: target.title, ok: false, error: String(err?.message || err) });
  }
}

async function ensureStarted(input) {
  if (initialized && child && !child.killed) return;
  initConfig = input;
  if (!controlServer) await startControlServer();

  let state;
  try {
    state = await spawnExternalPi(input, true);
  } catch (firstError) {
    // Graceful fallback if the user's external CLI doesn't support `-e` or our extension API.
    if (child && !child.killed) {
      try { child.kill(); } catch {}
    }
    child = null;
    try {
      state = await spawnExternalPi(input, false);
      emit({
        type: "notice",
        message: "已以兼容模式连接外部 Pi（该版本不支持挂载 Umeko 扩展工具）",
      });
    } catch {
      throw firstError;
    }
  }

  initialized = true;
  if (state?.model) activeModel = state.model;
  if (state?.thinkingLevel) thinkingLevel = state.thinkingLevel;
  sessionInfo = {
    id: state?.sessionId || input.sessionId || "",
    file: state?.sessionFile || input.sessionFile || "",
    workspace: input.workspace || input.defaultCwd || "",
    title: state?.sessionName || input.initialSessionTitle || "",
  };

  try {
    const modelsData = await sendRpc({ type: "get_available_models" }, 10000);
    availableModels = normalizeModelList(modelsData);
  } catch {
    availableModels = activeModel ? normalizeModelList([activeModel]) : [];
  }

  try {
    const levelsData = await sendRpc({ type: "get_available_thinking_levels" }, 6000);
    if (Array.isArray(levelsData) && levelsData.length) {
      thinkingLevels = levelsData.map(String);
    } else if (Array.isArray(levelsData?.levels) && levelsData.levels.length) {
      thinkingLevels = levelsData.levels.map(String);
    }
  } catch {}

  if (input.externalProvider && input.externalModel) {
    try {
      await sendRpc({ type: "set_model", provider: input.externalProvider, modelId: input.externalModel }, 8000);
      const updated = await sendRpc({ type: "get_state" }, 6000);
      if (updated?.model) activeModel = updated.model;
    } catch {}
  }
  if (input.reasoningEffort && thinkingLevels.includes(input.reasoningEffort)) {
    try {
      await sendRpc({ type: "set_thinking_level", level: input.reasoningEffort }, 6000);
      thinkingLevel = input.reasoningEffort;
    } catch {}
  }

  if (pendingRename) {
    const target = pendingRename;
    pendingRename = null;
    await applyRename(target);
  }

  emitExternalInfo();
  emit({ type: "ready", session: sessionInfo });
}

async function handleCommand(cmd) {
  emit.flush?.();
  if (!cmd || typeof cmd !== "object") return;
  const type = cmd.type;

  if (type === "umeko_response" || type === "control_result") {
    const waiter = controlPending.get(cmd.id);
    if (waiter) {
      controlPending.delete(cmd.id);
      waiter.resolve(cmd.result);
    }
    return;
  }
  if (type === "ui_response") {
    const payload = { type: "extension_ui_response", id: String(cmd.id || "") };
    if (cmd.cancelled) {
      payload.cancelled = true;
    } else if (typeof cmd.confirmed === "boolean") {
      payload.confirmed = cmd.confirmed;
    } else if (cmd.value !== undefined) {
      payload.value = String(cmd.value);
    } else {
      payload.confirmed = Boolean(cmd.approved ?? cmd.allow ?? true);
    }
    sendRpcFireAndForget(payload);
    return;
  }
  if (type === "dangerous_approval" || type === "set_reasoning_levels") {
    return;
  }
  if (type === "shutdown") {
    return shutdown();
  }
  if (type === "stop" || type === "abort") {
    const returned = queuedItems.splice(0);
    if (returned.length) emitQueued();
    await clearExternalQueue();
    if (returned.length) returnExternalQueue(returned);
    try { await sendRpc({ type: "abort" }, 6000); } catch {}
    return;
  }
  if (type === "rename") {
    const nextTitle = cleanSessionRenameTitle(cmd.title);
    if (!nextTitle) {
      emit({ type: "rename", id: cmd.id || sessionInfo.id || "", key: cmd.key, title: typeof cmd.title === "string" ? cmd.title : "", ok: false, error: "会话名称需为 1–120 个字符，且不能包含控制字符" });
      return;
    }
    const target = { id: cmd.id || "", key: cmd.key || "", title: nextTitle };
    if (!initialized || !child || child.killed) {
      pendingRename = target;
      return;
    }
    await applyRename(target);
    return;
  }

  try {
    await ensureStarted(cmd);
  } catch (err) {
    if (pendingRename) {
      const target = pendingRename;
      pendingRename = null;
      emit({ type: "rename", id: target.id, key: target.key, title: target.title, ok: false, error: String(err?.message || err) });
    }
    emit({ type: "error", message: String(err?.message || err) });
    emit({ type: "done", action: type || "warm" });
    return;
  }

  if (type === "warm") {
    emit({ type: "done", action: "warm" });
    return;
  }
  if (type === "refresh_external_models") {
    try {
      const modelsData = await sendRpc({ type: "get_available_models" }, 10000);
      availableModels = normalizeModelList(modelsData);
      const state = await sendRpc({ type: "get_state" }, 6000);
      if (state?.model) activeModel = state.model;
      if (state?.thinkingLevel) thinkingLevel = state.thinkingLevel;
      emitExternalInfo();
    } catch (err) {
      emit({ type: "notice", message: "刷新外部 Pi 模型列表失败：" + String(err?.message || err) });
    }
    return;
  }
  if (type === "set_external_model") {
    try {
      await sendRpc({ type: "set_model", provider: String(cmd.provider || ""), modelId: String(cmd.modelId || "") }, 10000);
      const state = await sendRpc({ type: "get_state" }, 6000);
      if (state?.model) activeModel = state.model;
      if (state?.thinkingLevel) thinkingLevel = state.thinkingLevel;
      try {
        const levelsData = await sendRpc({ type: "get_available_thinking_levels" }, 6000);
        if (Array.isArray(levelsData) && levelsData.length) thinkingLevels = levelsData.map(String);
        else if (Array.isArray(levelsData?.levels) && levelsData.levels.length) thinkingLevels = levelsData.levels.map(String);
      } catch {}
      emitExternalInfo();
    } catch (err) {
      emit({ type: "notice", message: "切换外部 Pi 模型失败：" + String(err?.message || err) });
    }
    return;
  }
  if (type === "set_reasoning") {
    const level = String(cmd.level || cmd.reasoningEffort || "off");
    try {
      await sendRpc({ type: "set_thinking_level", level }, 6000);
      thinkingLevel = level;
      emitExternalInfo();
    } catch {}
    return;
  }
  if (type === "compact") {
    activeAction = "compact";
    try {
      emit({ type: "compaction_event", eventId: "ext-manual-" + (++currentTurnId), mode: "manual", state: "running" });
      await sendRpc({ type: "compact", ...(cmd.instructions ? { customInstructions: cmd.instructions } : {}) }, 120000);
      emit({ type: "compaction_event", eventId: "ext-manual-" + currentTurnId, mode: "manual", state: "success" });
    } catch (err) {
      emit({ type: "error", message: String(err?.message || err) });
    } finally {
      activeAction = "";
      emit({ type: "done", action: "compact" });
    }
    return;
  }
  if (type === "edit-queue" || type === "delete-queue" || type === "steer-queued" || type === "promote-queue") {
    return serializeQueue(async () => {
      const selected = type === "promote-queue"
        ? queuedItems[0]
        : queuedItems.find(item => item.id === cmd.id);
      if (!selected) return;
      const remaining = queuedItems.filter(item => item !== selected);
      queuedItems = [];
      emitQueued();
      await clearExternalQueue();
      if (type === "edit-queue") {
        emit({ type: "queue_edited", text: selected.text, images: selected.images || [] });
        await requeueExternalItems(remaining);
        return;
      }
      if (type === "delete-queue") {
        await requeueExternalItems(remaining);
        return;
      }
      // steer-queued / promote-queue: interrupt current run with selected item, then re-queue remaining.
      const hadRunning = agentRunning || Boolean(activeAction);
      currentTurnId += 1;
      activeAction = "prompt";
      if (agentRunning) suppressAbortAgentEnd = true;
      try {
        if (hadRunning) {
          try { await sendRpc({ type: "abort" }, 6000); } catch {}
        }
        const images = Array.isArray(selected.images) && selected.images.length ? selected.images : undefined;
        const res = await sendRpc({
          type: "prompt",
          message: selected.text,
          ...(images ? { images } : {}),
        }, 15000);
        if (res?.disposition === "handled") {
          activeAction = "";
          suppressAbortAgentEnd = false;
          returnExternalQueue(remaining);
          emit({ type: "done", action: "prompt" });
          return;
        }
        await requeueExternalItems(remaining);
      } catch (err) {
        suppressAbortAgentEnd = false;
        returnExternalQueue([selected, ...remaining]);
        emit({ type: "notice", message: String(err?.message || err) });
        if (!agentRunning && activeAction) {
          activeAction = "";
          emit({ type: "done", action: "prompt" });
        }
      }
    });
  }
  if (type === "steer" || type === "native-steer" || type === "follow-up") {
    return serializeQueue(async () => {
      const text = String(cmd.text || "");
      const images = Array.isArray(cmd.images) && cmd.images.length ? cmd.images : undefined;
      const messageId = cmd.messageId || randomUUID();
      if (type === "steer") {
        const remaining = queuedItems.splice(0);
        if (remaining.length) emitQueued();
        const hadRunning = agentRunning || Boolean(activeAction);
        currentTurnId += 1;
        activeAction = "prompt";
        if (agentRunning) suppressAbortAgentEnd = true;
        try {
          if (remaining.length || hadRunning) await clearExternalQueue();
          if (hadRunning) {
            try { await sendRpc({ type: "abort" }, 6000); } catch {}
          }
          const res = await sendRpc({
            type: "prompt",
            message: text,
            ...(images ? { images } : {}),
          }, 15000);
          if (res?.disposition === "handled") {
            activeAction = "";
            suppressAbortAgentEnd = false;
            returnExternalQueue(remaining);
            emit({ type: "done", action: "prompt" });
            return;
          }
          if (remaining.length) await requeueExternalItems(remaining);
        } catch (err) {
          suppressAbortAgentEnd = false;
          returnExternalQueue(remaining);
          emit({ type: "queue_rejected", text, message: String(err?.message || err), messageId });
          if (!agentRunning && activeAction) {
            activeAction = "";
            emit({ type: "done", action: "prompt" });
          }
        }
        return;
      }
      const behavior = type === "follow-up" ? "followUp" : "steer";
      const mode = type === "follow-up" ? "followUp" : "steering";
      if (!agentRunning && !activeAction) {
        currentTurnId += 1;
        activeAction = "prompt";
        try {
          const res = await sendRpc({
            type: "prompt",
            message: text,
            ...(images ? { images } : {}),
          }, 30000);
          if (res?.disposition === "handled") {
            activeAction = "";
            emit({ type: "done", action: "prompt" });
          }
        } catch (err) {
          activeAction = "";
          emit({ type: "queue_rejected", text, message: String(err?.message || err), messageId });
          emit({ type: "done", action: "prompt" });
        }
        return;
      }
      const inflight = { id: messageId, text, mode, images: images || [], delivered: false };
      inflightQueued.push(inflight);
      try {
        const res = await sendRpc({
          type: "prompt",
          message: text,
          ...(images ? { images } : {}),
          streamingBehavior: behavior,
        }, 15000);
        const pos = inflightQueued.indexOf(inflight);
        if (pos >= 0) inflightQueued.splice(pos, 1);
        if (res?.disposition === "handled") {
          if (!agentRunning && activeAction) {
            activeAction = "";
            emit({ type: "done", action: "prompt" });
          }
          return;
        }
        if (res?.disposition === "started") {
          if (!activeAction) activeAction = "prompt";
          return;
        }
        if (!inflight.delivered && agentRunning) {
          queuedItems.push({ id: messageId, text, mode, images: images || [] });
          emitQueued();
        }
      } catch (err) {
        const pos = inflightQueued.indexOf(inflight);
        if (pos >= 0) inflightQueued.splice(pos, 1);
        emit({ type: "queue_rejected", text, message: String(err?.message || err), messageId });
      }
    });
  }
  if (type === "prompt") {
    currentTurnId += 1;
    activeAction = "prompt";
    if (cmd.externalProvider && cmd.externalModel &&
        (!activeModel || activeModel.provider !== cmd.externalProvider || activeModel.id !== cmd.externalModel)) {
      try {
        await sendRpc({ type: "set_model", provider: cmd.externalProvider, modelId: cmd.externalModel }, 10000);
        const state = await sendRpc({ type: "get_state" }, 6000);
        if (state?.model) activeModel = state.model;
      } catch (err) {
        emit({ type: "notice", message: "切换外部 Pi 模型失败：" + String(err?.message || err) });
      }
    }
    if (cmd.reasoningEffort && cmd.reasoningEffort !== thinkingLevel && thinkingLevels.includes(cmd.reasoningEffort)) {
      try {
        await sendRpc({ type: "set_thinking_level", level: cmd.reasoningEffort }, 6000);
        thinkingLevel = cmd.reasoningEffort;
      } catch {}
    }
    const images = Array.isArray(cmd.images) && cmd.images.length ? cmd.images : undefined;
    try {
      const res = await sendRpc({
        type: "prompt",
        message: String(cmd.text || ""),
        ...(images ? { images } : {}),
      }, 30000);
      if (res?.disposition === "handled") {
        activeAction = "";
        suppressAbortAgentEnd = false;
        emit({ type: "done", action: "prompt" });
      }
    } catch (err) {
      activeAction = "";
      emit({ type: "error", message: String(err?.message || err) });
      emit({ type: "done", action: "prompt" });
    }
    return;
  }
}

const stdinRl = createInterface({ input: process.stdin, crlfDelay: Infinity });
stdinRl.on("line", line => {
  const trimmed = line.trim();
  if (!trimmed) return;
  let cmd;
  try { cmd = JSON.parse(trimmed); } catch { return; }
  handleCommand(cmd).catch(err => {
    emit({ type: "error", message: String(err?.message || err) });
  });
});
stdinRl.on("close", shutdown);

function shutdown() {
  emit.flush?.();
  if (shuttingDown) return;
  shuttingDown = true;
  controlServer?.close();
  if (!child) process.exit(0);
  // Give Pi a chance to finish its pipe before the desktop's 2500 ms retire deadline.
  child.stdin.end();
  setTimeout(() => {
    if (!child.killed) child.kill();
    process.exit(0);
  }, 2000).unref();
}
