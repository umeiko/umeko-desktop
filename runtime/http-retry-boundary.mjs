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
import { GATEWAY_CONTINUATION_DELAYS, GATEWAY_TIMEOUT_MARKER, buildStagedContinuation } from "./network-retry.mjs";


export function createGatewayRecovery(isClosed) {
  const states = new WeakMap();
  function bind(session, { emit, retry, publishMessage, blocked = () => false }) {
    const boundary = bindHttpRetryBoundary(session);
    const state = {attempts: 0, inFlight: false, pending: null, drafts: null, emit, retry, publishMessage};
    states.set(session.sessionManager, state);
    return {
      get inFlight() { return state.inFlight; },
      observe(event) {
        const message = event.message;
        if (event.type === "agent_settled") {
          state.attempts = 0;
          state.inFlight = false;
          state.pending = state.drafts = null;
        }
        const ended = event.type === "message_end" && message?.role === "assistant";
        const recoverable = ended && message.stopReason === "error" &&
          (state.inFlight || message.errorMessage?.includes(GATEWAY_TIMEOUT_MARKER));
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
      state.drafts = {targetId: event.messageEntryId, timestamp: event.message.timestamp, entries: [
        {type: "context_edit", targetId: event.messageEntryId, replacement: null},
        {type: "custom_message", customType: "umeko-gateway-continue-context", display: false, content: staged.content},
        {type: "custom_message", customType: "umeko-gateway-continue", display: false, content: "continue"},
      ]};
    });
    pi.on("agent_before_settle", (event, ctx) => {
      const state = states.get(ctx.sessionManager);
      if (event.outcome !== "error" || !state?.drafts) return;
      const {targetId, timestamp, entries} = state.drafts;
      state.drafts = null;
      if (isClosed() || ctx.signal?.aborted) return;
      state.attempts++;
      state.inFlight = true;
      state.emit({type: "gateway_continuation", targetId, timestamp});
      return {continue: true, entries};
    });
  }
  return {bind, extension};
}
