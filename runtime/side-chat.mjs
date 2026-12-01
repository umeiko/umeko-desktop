// Side questions ("/btw"): one model request per question, answered from the
// current session's context while the main task keeps running. A side question
// never calls state(), prompt(), the tool loop or emits done, and never changes
// the main session's queue, approvals or run state.
//
// The prefix is the last request the main session actually sent (recorded in
// its onPayload hook), so it matches the main request byte for byte and can use
// the provider's prefix cache. Claude Code's /btw "sees everything in the
// conversation so far, except the reply Claude is still writing"
// (code.claude.com/docs/en/interactive-mode); the tool definitions are sent but
// no tool loop runs, as in opencode v2.4.3 session/generate.ts.
import { mergeClientIdentity, normalizeContext, PI_ATTRIBUTION, retryDelayMs } from "@earendil-works/pi-ai";

// opencode v2.4.3 packages/gui-plugins/src/btw/machine.ts:2 (300_000 ms).
export const SIDE_TIMEOUT_MS = 300_000;
// Claude Code replays the last 20 side questions; dsh-btw 0.6.6 replays 20.
export const SIDE_HISTORY_LIMIT = 20;
export const SIDE_USAGE_KIND = "side_chat";
const TEXT_EXCERPT = 600;
const ARGUMENT_EXCERPT = 200;

const textOf = content => typeof content === "string" ? content
  : Array.isArray(content) ? content.filter(block => block?.type === "text").map(block => block.text || "").join("\n") : "";
const toolCallsOf = message => message?.role === "assistant" && Array.isArray(message.content)
  ? message.content.filter(block => block?.type === "toolCall") : [];
const excerpt = (text, limit) => {
  const value = String(text || "").trim();
  return value.length > limit ? "…" + value.slice(-limit) : value;
};
function argumentSummary(args) {
  if (!args || typeof args !== "object") return "";
  let value;
  try { value = JSON.stringify(args); } catch { return ""; }
  return value.length > ARGUMENT_EXCERPT ? value.slice(0, ARGUMENT_EXCERPT) + "…" : value;
}

/** Split messages at the first assistant tool call that has no result yet. */
export function completeMessages(messages) {
  const resolved = new Set(messages.filter(message => message?.role === "toolResult").map(message => message.toolCallId));
  const cut = messages.findIndex(message => toolCallsOf(message).some(call => !resolved.has(call.id)));
  return cut < 0 ? { kept: messages, pending: [] } : { kept: messages.slice(0, cut), pending: messages.slice(cut) };
}

/** Describe the part of the main turn the side request cannot contain. */
export function describePending(pending, { running, approval }) {
  const lines = [];
  const assistant = [...pending].reverse().find(message => message?.role === "assistant");
  const resolved = new Set(pending.filter(message => message?.role === "toolResult").map(message => message.toolCallId));
  const calls = toolCallsOf(assistant).filter(call => !resolved.has(call.id));
  const text = excerpt(textOf(assistant?.content), TEXT_EXCERPT);
  if (calls.length) {
    const names = calls.map(call => `${call.name}(${argumentSummary(call.arguments)})`).join(", ");
    lines.push(running
      ? (approval ? `The main task is waiting for the user's approval to run: ${names}. Its result has not returned yet.`
        : `The main task is currently running a tool: ${names}. Its result has not returned yet.`)
      : `The main task stopped before this tool call finished: ${names}.`);
  } else if (running) {
    lines.push("The main task is writing its next reply; that reply is not included here.");
  }
  if (text) lines.push(`Latest assistant text in the main task: ${JSON.stringify(text)}`);
  return lines;
}

export function sideNote(question, statusLines) {
  return [
    "[Side question] The user asks this while the main task continues. Answer it from the conversation above. " +
      "Do not continue the main task and do not call tools: any tool call in this reply will not be run.",
    ...statusLines,
    "",
    question,
  ].join("\n");
}

export function historyMessages(history) {
  const rows = Array.isArray(history) ? history.slice(-SIDE_HISTORY_LIMIT) : [];
  return rows.flatMap(row => typeof row?.question === "string" && typeof row?.answer === "string" && row.answer
    ? [{ role: "user", content: row.question }, { role: "assistant", content: row.answer }] : []);
}

export function createSideChat({ emit, isRetryableAssistantError, timeoutMs = SIDE_TIMEOUT_MS, wait = defaultWait }) {
  const bindings = new WeakMap();
  const active = new Map();
  let current = null;

  function bind(session, options) {
    bindings.set(session, { ...options, last: null, pendingUsage: [] });
    current = session;
  }

  function unbind(session) {
    const binding = bindings.get(session);
    bindings.delete(session);
    if (current === session) current = null;
    for (const [id, run] of active) if (run.session === session) { run.controller.abort("closed"); active.delete(id); }
    return binding;
  }

  /** Called from the main session's onPayload hook with the configured body. */
  function recordMain(session, payload) {
    const binding = bindings.get(session);
    if (!binding) return;
    const body = { ...payload };
    delete body._umeko_gateway_continuation;
    const messages = session.agent.state.messages;
    binding.last = { json: JSON.stringify(body), anchor: messages[messages.length - 1] };
  }

  function observe(session, event) {
    if (event.type === "agent_settled") flushUsage(session);
  }

  function flushUsage(session) {
    const binding = bindings.get(session);
    if (!binding || session.isStreaming || !binding.pendingUsage.length) return;
    // Appending while a turn runs would place the entry between an assistant
    // tool call and its result. Pi's usage entries never enter the model context.
    for (const row of binding.pendingUsage.splice(0)) {
      session.sessionManager.appendUsage(SIDE_USAGE_KIND, row.provider, row.model, row.usage, "side question");
    }
    emitTotals(session);
  }

  function emitTotals(session) {
    const tokens = session.getSessionStats?.()?.tokens;
    if (!tokens) return;
    const side = { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 };
    for (const entry of session.sessionManager.getEntries())
      if (entry.type === "usage" && entry.kind === SIDE_USAGE_KIND && entry.usage)
        for (const key of Object.keys(side)) side[key] += Number(entry.usage[key]) || 0;
    emit({ type: "side_usage_totals", sessionId: session.sessionManager.getSessionId(),
      session: { input: tokens.input, output: tokens.output, cacheRead: tokens.cacheRead, cacheWrite: tokens.cacheWrite }, side });
  }

  /** Build the side request body from the main state. */
  async function prepare(session, binding, input) {
    const running = session.isStreaming;
    const state = session.agent.state.messages;
    const tail = binding.last ? state.slice(state.lastIndexOf(binding.last.anchor) + 1) : null;
    const approval = !!binding.pendingApproval?.();
    const appended = historyMessages(input.history);
    let base, model = session.model, status;
    if (running && binding.last && state.includes(binding.last.anchor)) {
      base = JSON.parse(binding.last.json);
      status = describePending(tail, { running, approval });
    } else {
      // Idle, or a compaction replaced the context since the last request:
      // send the current complete context, as the next main request would.
      const { kept, pending } = completeMessages(state);
      status = describePending(pending, { running, approval });
      base = { context: kept };
    }
    status.push(`Main task status: ${running ? approval ? "waiting for approval" : "running" : "idle"}.`);
    const extra = [...appended, { role: "user", content: sideNote(input.question, status) }];
    return { base, model, extra };
  }

  async function streamOnce(session, binding, prepared, signal, onText) {
    const config = session.agent.createLoopConfig();
    const model = prepared.model || config.model;
    let context;
    if (prepared.base.context) {
      let messages = prepared.base.context;
      if (config.transformContext) messages = await config.transformContext(messages, signal);
      context = normalizeContext({ messages: await config.convertToLlm(messages) });
    } else context = normalizeContext({ messages: [] });
    const onPayload = async (payload, requestModel) => {
      const body = prepared.base.context ? await binding.configure(payload, requestModel) : JSON.parse(JSON.stringify(prepared.base));
      delete body._umeko_gateway_continuation;
      body.messages = [...body.messages, ...prepared.extra];
      return body;
    };
    const apiKey = (config.getApiKey ? await config.getApiKey(model.provider) : undefined) || config.apiKey;
    const stream = await session.agent.streamFunction(model, context, {
      model, reasoning: config.reasoning, sessionId: config.sessionId, transport: config.transport,
      thinkingBudgets: config.thinkingBudgets, maxRetryDelayMs: config.maxRetryDelayMs,
      apiKey, identity: mergeClientIdentity({ attribution: PI_ATTRIBUTION }, config.identity), signal, onPayload,
    });
    for await (const event of stream) {
      if (event.type === "text_delta") onText(event.delta);
    }
    return stream.result();
  }

  async function ask(input) {
    const session = current, binding = session && bindings.get(session);
    const id = String(input.id || "");
    if (!id) return;
    if (!session || !binding) { emit({ type: "side_done", id, state: "error", error: "Pi instance is not available" }); return; }
    const controller = new AbortController();
    const run = { session, controller, timedOut: false };
    active.set(id, run);
    const timer = setTimeout(() => { run.timedOut = true; controller.abort("timeout"); }, timeoutMs);
    timer.unref?.();
    const sessionId = session.sessionManager.getSessionId();
    try {
      const prepared = await prepare(session, binding, input);
      emit({ type: "side_start", id, sessionId });
      const retry = session.settingsManager?.getRetrySettings?.() || { enabled: false, maxRetries: 0, baseDelayMs: 0 };
      for (let attempt = 0; ; attempt++) {
        let text = "";
        const message = await streamOnce(session, binding, prepared, controller.signal, delta => {
          text += delta;
          emit({ type: "side_delta", id, text: delta });
        });
        if (controller.signal.aborted) {
          emit({ type: "side_done", id, state: run.timedOut ? "error" : "cancelled", text, error: run.timedOut ? "timeout" : "" });
          return;
        }
        if (message.stopReason === "error" && retry.enabled !== false && attempt < retry.maxRetries &&
            isRetryableAssistantError(message)) {
          const delayMs = retryDelayMs(retry, attempt + 1);
          emit({ type: "side_retry", id, attempt: attempt + 1, maxAttempts: retry.maxRetries, delayMs });
          await wait(delayMs, controller.signal);
          if (controller.signal.aborted) continue;
          continue;
        }
        const tools = toolCallsOf(message).map(call => call.name);
        const failed = message.stopReason === "error";
        if (message.usage && !failed) {
          binding.pendingUsage.push({ provider: message.provider || session.model?.provider || "", model: message.responseModel || message.model || "", usage: message.usage });
        }
        emit({ type: "side_done", id, state: failed ? "error" : "done", text: textOf(message.content) || text,
          tools, error: failed ? message.errorMessage || "" : "",
          usage: message.usage ? { input: message.usage.input, output: message.usage.output,
            cacheRead: message.usage.cacheRead, cacheWrite: message.usage.cacheWrite } : null });
        flushUsage(session);
        return;
      }
    } catch (error) {
      const cancelled = controller.signal.aborted && !run.timedOut;
      emit({ type: "side_done", id, state: cancelled ? "cancelled" : "error", error: run.timedOut ? "timeout" : cancelled ? "" : error.message });
    } finally {
      clearTimeout(timer);
      active.delete(id);
    }
  }

  function handle(input) {
    if (input.type === "side_cancel") {
      for (const id of Array.isArray(input.ids) ? input.ids : [input.id]) active.get(String(id))?.controller.abort("cancelled");
      return;
    }
    if (input.type === "side_totals") { if (current) emitTotals(current); return; }
    void ask(input);
  }

  return { bind, unbind, recordMain, observe, handle, active };
}

function defaultWait(ms, signal) {
  return new Promise(resolve => {
    if (signal?.aborted) return resolve();
    const timer = setTimeout(done, ms);
    function done() { clearTimeout(timer); signal?.removeEventListener("abort", done); resolve(); }
    signal?.addEventListener("abort", done, { once: true });
  });
}
