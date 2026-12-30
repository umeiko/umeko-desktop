// AgentSession's public autoRetryEnabled/setAutoRetryEnabled API controls only
// the completed HTTP attempt's outer retry boundary. Restore it after Pi emits
// its public agent_settled event; connection failures keep their normal policy.
const MANAGED_HTTP_FINAL = /(?:^|[^A-Za-z0-9_])umeko_http_retry_finished(?:$|[^A-Za-z0-9_])/;

export function bindHttpRetryBoundary(session) {
  let previous, pending = false, closed = false;
  const restore = () => {
    if (!pending) return;
    pending = false;
    session.setAutoRetryEnabled(previous);
  };
  return {
    observe(event, skipRetry = false) {
      if (closed) return;
      if (event.type === 'agent_settled') {
        restore();
        return;
      }
      const message = event.message;
      if (event.type !== 'message_end' || message?.role !== 'assistant' ||
          message.stopReason !== 'error' || typeof message.errorMessage !== 'string' ||
          (!skipRetry && !MANAGED_HTTP_FINAL.test(message.errorMessage)) || pending) return;
      previous = session.autoRetryEnabled;
      // A session with retry already disabled needs no temporary change.
      if (!previous) return;
      pending = true;
      session.setAutoRetryEnabled(false);
    },
    close() {
      if (closed) return;
      closed = true;
      restore();
    },
  };
}
import {
  GATEWAY_CONTINUATION_DELAYS,
  GATEWAY_TIMEOUT_MARKER,
  STREAM_DISCONNECT_MARKER,
  LARGE_WRITE_STREAM_BYTES,
  MAX_LARGE_WRITE_RECOVERIES,
  buildLargeWriteRecoveryMessage,
  buildStagedContinuation,
  extractWritePath,
  formatWriteInterruptedToolResult,
  isNonRecoverableWriteError,
  isPayloadSizeWriteError,
  isWriteToolCall,
  transientFailure,
} from "./network-retry.mjs";

export function canContinueStream(error = "", inFlight = false) {
  if (isNonRecoverableWriteError(error) ||
      /\b(?:400|404|422|abort(?:ed|error)?|cancel(?:led|ed)?)\b|invalid.?request|permission.?denied|forbidden|umeko_request_failed/i.test(error)) return false;
  // The gateway also uses the localized disconnect summary for failures
  // before streaming. Only the transport knows when the stream was cut.
  return error.includes(GATEWAY_TIMEOUT_MARKER) || error.includes(STREAM_DISCONNECT_MARKER) ||
    /IncompleteRead|RemoteDisconnected|ConnectionResetError|ECONNRESET|STREAM_(?:INTERRUPTED|INCOMPLETE)_ERROR/i.test(error) ||
    (inFlight && transientFailure(error));
}

function compactWriteArgs(name, path) {
  const args = {};
  if (name === "remote_files") args.action = "write";
  if (path) args.path = path;
  return args;
}

function detectInterruptedWrite(streamedTools, message, errorMessage) {
  if (isNonRecoverableWriteError(errorMessage)) return null;
  const sizeError = isPayloadSizeWriteError(errorMessage);
  const candidates = [];
  for (const entry of streamedTools.values()) {
    if (!entry?.name) continue;
    if (!isWriteToolCall(entry.name, entry.args, entry.rawPrefix)) continue;
    candidates.push(entry);
  }
  if (!candidates.length && Array.isArray(message?.content)) {
    for (const block of message.content) {
      if (block?.type !== "toolCall" || !block.name) continue;
      if (!isWriteToolCall(block.name, block.arguments, "")) continue;
      let rawBytes = 0;
      try {
        rawBytes = Buffer.byteLength(JSON.stringify(block.arguments ?? {}), "utf8");
      } catch {}
      candidates.push({
        id: typeof block.id === "string" ? block.id : "",
        name: block.name,
        rawBytes,
        rawPrefix: "",
        args: block.arguments,
        path: extractWritePath(block.name, block.arguments, ""),
        finished: false,
      });
    }
  }
  if (!candidates.length) return null;
  candidates.sort((a, b) => (b.rawBytes || 0) - (a.rawBytes || 0));
  const best = candidates[0];
  if (!sizeError && (best.rawBytes || 0) < LARGE_WRITE_STREAM_BYTES) return null;
  const path = best.path || extractWritePath(best.name, best.args, best.rawPrefix);
  const id = best.id || `write-interrupted-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
  return {
    id,
    name: best.name,
    path,
    args: compactWriteArgs(best.name, path),
    rawBytes: best.rawBytes || 0,
  };
}


export function createGatewayRecovery(isClosed) {
  const states = new WeakMap();
  function bind(session, { emit, retry, publishMessage, blocked = () => false }) {
    const boundary = bindHttpRetryBoundary(session);
    const state = {
      attempts: 0,
      writeAttempts: 0,
      inFlight: false,
      pending: null,
      pendingWrite: null,
      drafts: null,
      streamedTools: new Map(),
      emit,
      retry,
      publishMessage,
    };
    states.set(session.sessionManager, state);
    return {
      get inFlight() { return state.inFlight; },
      observe(event, willRetry = false) {
        const message = event.message;
        if (event.type === "agent_settled") {
          state.attempts = 0;
          state.writeAttempts = 0;
          state.inFlight = false;
          state.pending = state.pendingWrite = state.drafts = null;
          state.streamedTools.clear();
        }
        if (event.type === "message_start") {
          if (message?.role === "user") {
            state.writeAttempts = 0;
            state.streamedTools.clear();
          } else if (message?.role === "assistant") {
            state.streamedTools.clear();
          }
        }
        if (event.type === "turn_start") {
          state.streamedTools.clear();
        }
        if (event.type === "message_update") {
          const update = event.assistantMessageEvent ?? {};
          const { type, contentIndex, partial, toolCall, delta } = update;
          if (["toolcall_start", "toolcall_delta", "toolcall_end"].includes(type) &&
              Number.isSafeInteger(contentIndex) && contentIndex >= 0 &&
              (state.streamedTools.size < 32 || state.streamedTools.has(contentIndex))) {
            const block = toolCall ?? partial?.content?.[contentIndex];
            const entry = state.streamedTools.get(contentIndex) || {
              id: "", name: "", rawBytes: 0, rawPrefix: "", args: null, path: "", finished: false,
            };
            if (typeof block?.id === "string" && block.id) entry.id = block.id.slice(0, 256);
            if (typeof block?.name === "string" && block.name) entry.name = block.name.slice(0, 128);
            if (block?.arguments && typeof block.arguments === "object") entry.args = block.arguments;
            if (typeof delta === "string" && delta) {
              entry.rawBytes += Buffer.byteLength(delta, "utf8");
              if (entry.rawPrefix.length < 4096) {
                entry.rawPrefix += delta.slice(0, 4096 - entry.rawPrefix.length);
              }
            }
            if (!entry.path && entry.name) {
              entry.path = extractWritePath(entry.name, entry.args, entry.rawPrefix);
            }
            if (type === "toolcall_end") {
              entry.finished = true;
              if (!entry.rawBytes && block?.arguments) {
                try {
                  entry.rawBytes = Buffer.byteLength(JSON.stringify(block.arguments), "utf8");
                } catch {}
              }
            }
            state.streamedTools.set(contentIndex, entry);
          }
        }
        const ended = event.type === "message_end" && message?.role === "assistant";
        const interruptedWrite = ended && message.stopReason === "error" &&
          state.writeAttempts < MAX_LARGE_WRITE_RECOVERIES && !isClosed() && !blocked()
          ? detectInterruptedWrite(state.streamedTools, message, message.errorMessage || "")
          : null;
        if (interruptedWrite) {
          state.inFlight = false;
          state.streamedTools.clear();
          boundary.observe(event, true);
          const toolErrorText = formatWriteInterruptedToolResult({
            name: interruptedWrite.name,
            path: interruptedWrite.path,
            bytes: interruptedWrite.rawBytes,
          });
          state.pendingWrite = { message, call: interruptedWrite, toolErrorText };
          state.emit({
            type: "tool",
            id: interruptedWrite.id,
            name: interruptedWrite.name,
            args: interruptedWrite.args,
            state: "error",
            result: toolErrorText,
          });
          return true;
        }
        if (ended) state.streamedTools.clear();
        const recoverable = ended && message.stopReason === "error" &&
          canContinueStream(message.errorMessage, state.inFlight) &&
          (state.inFlight || message.errorMessage?.includes(GATEWAY_TIMEOUT_MARKER) || !willRetry);
        if (ended) state.inFlight = false;
        boundary.observe(event, recoverable);
        if (recoverable && state.attempts < GATEWAY_CONTINUATION_DELAYS.length && !isClosed() && !blocked()) {
          state.pending = message;
          return true;
        }
        return false;
      },
      close() {
        states.delete(session.sessionManager);
        boundary.close();
      },
    };
  }
  function extension(pi) {
    pi.on("turn_end", async (event, ctx) => {
      const state = states.get(ctx.sessionManager);
      if (state?.pendingWrite && state.pendingWrite.message === event.message) {
        const { call, toolErrorText } = state.pendingWrite;
        state.pendingWrite = null;
        const signal = ctx.signal;
        if (signal?.aborted || isClosed()) return;
        if (ctx.hasPendingMessages()) return;
        const nextAttempt = state.writeAttempts + 1;
        const recoveryPrompt = buildLargeWriteRecoveryMessage({
          name: call.name,
          path: call.path,
          bytes: call.rawBytes,
          reason: "gateway",
          attempt: nextAttempt,
          maxAttempts: MAX_LARGE_WRITE_RECOVERIES,
        });
        state.drafts = {
          kind: "write-too-large",
          targetId: event.messageEntryId,
          timestamp: event.message.timestamp,
          entries: [
            { type: "context_edit", targetId: event.messageEntryId, replacement: null },
            {
              type: "custom",
              customType: "umeko-write-interrupted",
              data: {
                version: 1,
                id: call.id,
                name: call.name,
                args: call.args,
                path: call.path,
                bytes: call.rawBytes,
                result: toolErrorText,
                timestamp: event.message.timestamp,
              },
            },
            {
              type: "custom_message",
              customType: "umeko-write-too-large-recovery",
              display: false,
              content: recoveryPrompt,
              details: {
                version: 1,
                tool: call.name,
                path: call.path,
                bytes: call.rawBytes,
                attempt: nextAttempt,
                maxAttempts: MAX_LARGE_WRITE_RECOVERIES,
              },
            },
          ],
        };
        return;
      }
      if (!state?.pending || state.pending !== event.message) return;
      state.pending = null;
      const signal = ctx.signal;
      if (signal?.aborted || isClosed()) return;
      if (ctx.hasPendingMessages()) {
        state.publishMessage(event.message);
        return;
      }
      const delayMs = GATEWAY_CONTINUATION_DELAYS[state.attempts];
      state.retry({active: true, waiting: true, continuation: true, attempt: state.attempts + 1,
        maxAttempts: GATEWAY_CONTINUATION_DELAYS.length, delayMs, startedAt: Date.now()});
      await new Promise(resolve => {
        const timer = setTimeout(finish, delayMs);
        function finish() {
          clearTimeout(timer);
          signal?.removeEventListener("abort", finish);
          resolve();
        }
        signal?.addEventListener("abort", finish, {once: true});
      });
      state.retry({active: false});
      if (signal?.aborted || isClosed()) return;
      if (ctx.hasPendingMessages()) {
        state.publishMessage(event.message);
        return;
      }
      const staged = buildStagedContinuation(ctx.sessionManager.getBranch());
      state.drafts = {kind: "gateway-timeout", targetId: event.messageEntryId, timestamp: event.message.timestamp, entries: [
        {type: "context_edit", targetId: event.messageEntryId, replacement: null},
        {type: "custom_message", customType: "umeko-gateway-continue-context", display: false, content: staged.content, details: staged.details},
        {type: "custom_message", customType: "umeko-gateway-continue", display: false, content: "continue"},
      ]};
    });
    pi.on("agent_before_settle", (event, ctx) => {
      const state = states.get(ctx.sessionManager);
      if (event.outcome !== "error" || !state?.drafts) return;
      const { kind, targetId, timestamp, entries } = state.drafts;
      state.drafts = null;
      if (isClosed() || ctx.signal?.aborted) return;
      if (kind === "write-too-large") {
        state.writeAttempts++;
        return { continue: true, entries };
      }
      state.attempts++;
      state.inFlight = true;
      state.emit({type: "gateway_continuation", targetId, timestamp});
      return {continue: true, entries};
    });
  }
  return {bind, extension};
}
