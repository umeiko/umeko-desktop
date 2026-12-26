// QuoteMem is optional. Resolve the SDK from the same verified bundle as
// the running service, only for opted-in desktop turns.
import { randomUUID } from "node:crypto";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

async function connect(client) {
  const { HookMemory, resolveSettings, makeLog } = await import(pathToFileURL(client.hooks).href);
  const env = Object.fromEntries(Object.entries(process.env).filter(([key]) =>
    /^(PATH|HOME|USERPROFILE|USER|SYSTEMROOT|WINDIR|TEMP|TMP|TMPDIR|LANG|LC_ALL|APPDATA|LOCALAPPDATA)$/i.test(key)));
  Object.assign(env, {
    QUOTEMEM_URL: client.url, QUOTEMEM_DATA_DIR: client.data,
    QUOTEMEM_STATE_DIR: join(client.data, "umeko-hooks"), QUOTEMEM_USER_ID: "umeko",
    QUOTEMEM_TOKEN_FILE: join(client.data, "token"), QUOTEMEM_AUTOSTART: "0",
    QUOTEMEM_CAPTURE_EVERY: "1", QUOTEMEM_FORGET: "off", QUOTEMEM_RECALL_TIMEOUT_MS: "1200",
  });
  const settings = resolveSettings({}, env, { client: "umeko" });
  if (settings.problem) throw new Error("QuoteMem unavailable");
  return new HookMemory({ settings, host: "umeko", env, log: makeLog(settings, () => {}) });
}

function abortError() {
  return Object.assign(new Error("aborted"), { name: "AbortError" });
}

function raceAbort(promise, signal) {
  if (!signal) return promise;
  if (signal.aborted) {
    Promise.resolve(promise).catch(() => {});
    return Promise.reject(abortError());
  }
  return new Promise((resolve, reject) => {
    const onAbort = () => {
      Promise.resolve(promise).catch(() => {});
      reject(abortError());
    };
    signal.addEventListener("abort", onAbort, { once: true });
    Promise.resolve(promise).then(
      value => { signal.removeEventListener("abort", onAbort); resolve(value); },
      error => { signal.removeEventListener("abort", onAbort); reject(error); },
    );
  });
}

export function createQuoteMemory({ open = connect, warn = () => {}, onInjection = () => {} } = {}) {
  let active, connection;
  function extension(pi) {
    pi.on("context", (event, ctx) => {
      if (!active?.context || active.session !== ctx.sessionManager.getSessionId()) return;
      // This array goes only to the model. Do not append recall to the transcript,
      // repeat it on each tool call, or send it back through capture.
      const messages = event.messages.slice();
      const index = messages.findLastIndex(message => message.role === "user");
      if (index < 0) return;
      const timestamp = messages[index].timestamp;
      messages.splice(index, 0, { role: "custom", customType: "umeko-quotemem",
        content: active.context, display: false, timestamp: Date.now() });
      // Context is rebuilt for tool calls. Report the original user turn only
      // once, and never treat setup or availability notices as memories.
      if (active.report && timestamp) {
        active.report = false;
        onInjection({ sessionId: active.session, timestamp, context: active.context, url: active.url });
      }
      return { messages };
    });
    pi.on("session_shutdown", async (_event, ctx) => {
      if (!connection) return;
      try { await connection.memory.end({ session: ctx.sessionManager.getSessionId() }); }
      catch { warn(); }
      connection = undefined;
    });
  }

  async function run(client, session, cancelled, send, signal) {
    const stopped = () => Boolean(cancelled?.() || signal?.aborted);
    // Short-circuit immediately when an AbortSignal is already aborted (stop or steer);
    // keep the legacy cancelled() path entering finally so memory.reply records completed=false.
    if (signal?.aborted) return;
    if (!client?.text || !client.hooks || !client.data || !/^http:\/\/127\.0\.0\.1:\d+$/.test(client.url)) {
      if (!stopped()) return send();
      return;
    }
    const id = session.sessionManager.getSessionId();
    const turn = { session: id, turn: randomUUID() };
    let memory, context, kind;
    try {
      if (connection?.url !== client.url || connection.data !== client.data || connection.hooks !== client.hooks) {
        const opened = await raceAbort(open(client), signal);
        if (signal?.aborted) return;
        connection = { url: client.url, data: client.data, hooks: client.hooks, memory: opened };
      }
      memory = connection.memory;
      ({ context, kind } = await raceAbort(memory.prompt({ ...turn, text: client.text }), signal));
    } catch {
      if (stopped()) return;
      warn();
      return send();
    }
    let final, completed = false;
    active = { session: id, context, url: client.url, report: kind === "recall" };
    const off = session.subscribe(event => {
      if (event.type !== "message_end") return;
      if (event.message.role === "assistant") final = event.message;
      if (event.message.role === "user") final = undefined;
    });
    try {
      if (stopped()) return;
      await send();
      completed = !stopped() && final?.stopReason === "stop";
    } finally {
      off();
      active = undefined;
      const text = completed && Array.isArray(final.content) ? final.content.filter(part => part.type === "text").map(part => part.text).join("\n") : "";
      try { await raceAbort(memory.reply({ ...turn, text, completed }), signal); }
      catch { if (!stopped()) warn(); }
    }
  }
  return { extension, run };
}
