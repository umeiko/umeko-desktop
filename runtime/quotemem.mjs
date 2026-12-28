// QuoteMem is optional. Resolve the SDK from the same verified bundle as
// the running service, only for opted-in desktop turns.
import { randomUUID } from "node:crypto";
import { dirname, join } from "node:path";
import { pathToFileURL } from "node:url";

const DEFAULT_REPLY_TIMEOUT_MS = 1500;

function resolveReplyTimeoutMs(value) {
  const parsed = Number(value ?? process.env.QUOTEMEM_REPLY_TIMEOUT_MS);
  return Number.isFinite(parsed) && parsed > 0 ? parsed : DEFAULT_REPLY_TIMEOUT_MS;
}

async function connect(client) {
  const sdk = await import(pathToFileURL(client.hooks).href);
  const env = Object.fromEntries(Object.entries(process.env).filter(([key]) =>
    /^(PATH|HOME|USERPROFILE|USER|SYSTEMROOT|WINDIR|TEMP|TMP|TMPDIR|LANG|LC_ALL|APPDATA|LOCALAPPDATA)$/i.test(key)));
  Object.assign(env, {
    QUOTEMEM_URL: client.url, QUOTEMEM_DATA_DIR: client.data,
    QUOTEMEM_STATE_DIR: join(client.data, "umeko-hooks"), QUOTEMEM_USER_ID: "umeko",
    QUOTEMEM_ENV_FILE: join(client.data, "umeko-hooks", "env"),
    QUOTEMEM_TOKEN_FILE: join(client.data, "token"), QUOTEMEM_AUTOSTART: "0",
    QUOTEMEM_CAPTURE_EVERY: "1", QUOTEMEM_FORGET: "auto", QUOTEMEM_RECALL_TIMEOUT_MS: "1200",
    QUOTEMEM_REPLY_TIMEOUT_MS: String(resolveReplyTimeoutMs()),
  });
  const settings = sdk.resolveSettings({}, env, { client: "umeko" });
  if (settings.problem) throw new Error("QuoteMem unavailable");
  const memory = new sdk.HookMemory({ settings, host: "umeko", env, keepsTranscript: true,
    reliableEnd: false, log: sdk.makeLog(settings, () => {}) });
  return { memory, forgetHeader: sdk.FORGET_HEADER, async tools(session) {
    // Earlier desktop bundles already ship the same stdio server beside core.
    const server = sdk.hookToolServer ? sdk.hookToolServer(env, session) : {
      command: process.execPath, args: [join(dirname(client.hooks), "..", "dsh", "server.mjs")],
      env: { ...env, QUOTEMEM_AUTO: "1", QUOTEMEM_SESSION_ID: session },
    };
    if (!server) return;
    const { McpClient, StdioTransport } = await import("@earendil-works/pi-mcp");
    const mcp = new McpClient({ name: "Umeko", version: "1", requestTimeoutMs: 2000 });
    try {
      await mcp.connect(new StdioTransport({ ...server, inheritEnv: false }));
      return { mcp, definitions: await mcp.listTools({ timeoutMs: 2000 }) };
    } catch (error) {
      await mcp.close();
      throw error;
    }
  } };
}

async function boundedCall(workFn, timeoutMs, onError) {
  let timer;
  let timedOut = false;
  const work = Promise.resolve().then(workFn);
  // Always attach a rejection handler so a late failure after timeout never becomes unhandled.
  work.catch(() => { if (timedOut) onError(); });
  try {
    await Promise.race([
      work,
      new Promise(resolve => {
        timer = setTimeout(() => {
          timedOut = true;
          resolve();
        }, timeoutMs);
        timer.unref?.();
      }),
    ]);
  } catch {
    onError();
  } finally {
    clearTimeout(timer);
  }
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

export function createQuoteMemory({
  open = connect, warn = () => {}, onInjection = () => {}, replyTimeoutMs,
} = {}) {
  let active, connection, api, preparing = false;
  const names = new Set();

  async function close() {
    const previous = connection;
    connection = undefined;
    if (!previous) return;
    try {
      if (previous.pending) previous.pending.then(tools => tools?.mcp.close()).catch(() => warn());
      await previous.tools?.mcp.close();
    } catch { warn(); }
    await boundedCall(() => previous.memory.end({ session: previous.session }), resolveReplyTimeoutMs(replyTimeoutMs), warn);
  }

  function registerTools(definitions) {
    for (const { name, description, inputSchema, annotations } of definitions) {
      if (!name.startsWith("quotemem_")) continue;
      // QuoteMem owns the forget plan, consent semantics and token validation.
      // Do not opt future destructive operations into this flow.
      if (annotations?.destructiveHint && !["quotemem_forget_prepare", "quotemem_forget_confirm"].includes(name)) continue;
      api.registerTool({ name, label: annotations?.title || name, description, parameters: inputSchema,
        annotations, exposure: "model-only", defaultActive: false, executionMode: "sequential",
        async execute(_id, args, signal, _update, ctx) {
          const turn = active;
          const owner = turn?.owner;
          const allowed = () => owner && owner === connection && turn === active &&
            owner.session === ctx.sessionManager.getSessionId() && !turn.cancelled() &&
            !turn.signal?.aborted && !signal?.aborted &&
            owner.tools?.definitions.some(tool => tool.name === name);
          if (!allowed()) throw new Error("QuoteMem unavailable");
          const result = await owner.tools.mcp.callTool(name, args, { signal, timeoutMs: 600000 });
          if (result.isError) throw new Error(result.content[0]?.text || "QuoteMem unavailable");
          if (!allowed()) throw new Error("QuoteMem unavailable");
          return { content: result.content, details: {} };
        },
      });
      names.add(name);
    }
  }

  function activate(owner) {
    if (!names.size) return;
    try {
      const current = api.getActiveTools().filter(name => !names.has(name));
      const available = owner?.tools?.definitions.filter(tool => names.has(tool.name)) ?? [];
      api.setActiveTools([...current, ...available.map(tool => tool.name)]);
    } catch { warn(); }
  }

  function discover(owner) {
    if (!owner.toolsFor || owner.pending || owner.tools) return;
    owner.until = Date.now() + 400;
    // An idle stdio child can exit even if the QuoteMem HTTP service stays up.
    // Invalidate only its own handle. Never replay a possibly completed call.
    const pending = owner.toolsFor(owner.session).then(ready => {
      const drop = () => {
        if (owner.pending === pending) owner.pending = undefined;
        if (ready && owner.tools === ready) {
          owner.tools = undefined;
          if (active?.owner === owner) activate(null);
        }
      };
      ready?.mcp?.onClose?.(drop);
      if (ready?.mcp?.connectionState === "closed") return drop();
      return ready;
    }).catch(() => { if (owner.pending === pending) owner.pending = undefined; });
    owner.pending = pending;
  }

  async function enableTools(owner, signal) {
    if (signal?.aborted) return;
    if (owner.pending) {
      let timer, onAbort;
      try {
        const pending = owner.pending;
        const racers = [
          pending,
          new Promise(resolve => {
            timer = setTimeout(() => resolve(false), Math.max(0, owner.until - Date.now()));
          }),
        ];
        if (signal) {
          racers.push(new Promise(resolve => {
            onAbort = () => resolve(false);
            if (signal.aborted) onAbort();
            else signal.addEventListener("abort", onAbort, { once: true });
          }));
        }
        const ready = await Promise.race(racers);
        if (signal?.aborted) return;
        if (ready !== false && owner === connection && owner.pending === pending) {
          owner.pending = undefined;
          if (ready) {
            owner.tools = ready;
            registerTools(ready.definitions);
          }
        }
      } catch { if (!signal?.aborted) warn(); }
      finally {
        clearTimeout(timer);
        if (onAbort) signal.removeEventListener("abort", onAbort);
      }
    }
    if (!signal?.aborted) activate(owner);
  }

  function sameService(client) {
    return connection && client?.text && client.url === connection.url && client.instance === connection.instance &&
      client.data === connection.data && client.hooks === connection.hooks;
  }

  async function begin(owner, text, cancelled, signal) {
    const turn = { session: owner.session, turn: randomUUID() };
    let { context, kind, receipts } = await raceAbort(owner.memory.prompt({ ...turn, text }), signal);
    if (receipts?.length || owner.forgetHeader && context?.startsWith(owner.forgetHeader)) kind = "forget";
    return { owner, turn, cancelled, signal, context, kind, receipts, report: kind === "recall" || kind === "forget" };
  }

  async function finish(current, sent) {
    if (!current) return;
    const { owner, turn, final, cancelled, signal } = current;
    const stopped = () => Boolean(cancelled?.() || signal?.aborted);
    const completed = sent && !stopped() && final?.stopReason === "stop";
    const text = completed && Array.isArray(final.content)
      ? final.content.filter(part => part.type === "text").map(part => part.text).join("\n") : "";
    await boundedCall(
      () => raceAbort(owner.memory.reply({ ...turn, text, completed }), signal),
      resolveReplyTimeoutMs(replyTimeoutMs),
      () => { if (!stopped()) warn(); },
    );
  }
  function extension(pi) {
    api = pi;
    // Pi delivers native follow-ups and steering inside the original prompt().
    // Rotate the hook turn only on delivery, before Pi builds the next context.
    pi.on("message_start", async ({ message }, ctx) => {
      if (message.role !== "user" || !active || active.owner.session !== ctx.sessionManager.getSessionId()) return;
      if (active.next) {
        const { owner, next, cancelled, signal } = active;
        await finish(active, true);
        active = undefined;
        if (cancelled() || signal?.aborted || owner !== connection) return;
        try {
          discover(owner);
          active = await begin(owner, next.text, cancelled, signal);
          if (!cancelled() && !signal?.aborted && owner.pending) await enableTools(owner, signal);
        } catch { if (!cancelled() && !signal?.aborted) warn(); }
      }
      if (active) active.timestamp ??= message.timestamp;
    });
    pi.on("context", (event, ctx) => {
      if (!active?.context || active.owner.session !== ctx.sessionManager.getSessionId()) return;
      // Pi rebuilds this array on tool calls. Keep the note out of the transcript and capture.
      const messages = event.messages.slice();
      const index = messages.findLastIndex(message => message.role === "user");
      if (index < 0) return;
      const timestamp = messages[index].timestamp;
      if (active.timestamp && timestamp !== active.timestamp) return;
      messages.splice(index, 0, { role: "custom", customType: "umeko-quotemem",
        content: active.context, display: false, timestamp: Date.now() });
      // Context is rebuilt for tool calls. Report the original user turn only
      // once, including a delayed receipt that arrived alongside recall.
      if (active.report && timestamp) {
        active.report = false;
        onInjection({ kind: active.kind, sessionId: active.owner.session, timestamp, context: active.context,
          url: active.owner.url, instance: active.owner.instance,
          ...(active.receipts?.length ? { receipts: active.receipts } : {}) });
      }
      return { messages };
    });
    pi.on("session_compact", async (_event, ctx) => {
      const session = ctx.sessionManager.getSessionId();
      if (session !== connection?.session) return;
      try { await connection.memory.compacted?.({ session }); } catch { warn(); }
    });
    pi.on("session_shutdown", close);
  }

  async function run(client, session, cancelled, send, signal) {
    const stopped = () => Boolean(cancelled?.() || signal?.aborted);
    // Short-circuit immediately when an AbortSignal is already aborted (stop or steer);
    // keep the legacy cancelled() path entering finally so memory.reply records completed=false.
    if (signal?.aborted) return;
    if (!client?.text || !client.hooks || !client.data || !/^http:\/\/127\.0\.0\.1:\d+$/.test(client.url)) {
      try { await raceAbort(close(), signal); } catch { if (signal?.aborted) return; }
      if (!stopped()) return send();
      return;
    }
    const id = session.sessionManager.getSessionId();
    preparing = true;
    try {
      const fresh = !sameService(client) || connection.session !== id;
      if (fresh) {
        await raceAbort(close(), signal);
        if (signal?.aborted) return;
        const opened = await raceAbort(open(client), signal);
        if (signal?.aborted) return;
        connection = { url: client.url, instance: client.instance, data: client.data, hooks: client.hooks, session: id,
          memory: opened.memory, forgetHeader: opened.forgetHeader, toolsFor: opened.tools };
      }
      discover(connection);
      if (fresh && connection.memory.sessionStarted) {
        await raceAbort(connection.memory.sessionStarted({ session: id }), signal);
        if (signal?.aborted) return;
      }
      active = await begin(connection, client.text, cancelled, signal);
      if (!stopped()) await enableTools(connection, signal);
    } catch {
      if (!stopped()) warn();
    } finally {
      preparing = false;
    }
    if (!active) return stopped() ? undefined : send();
    let sent = false;
    const off = session.subscribe(event => {
      if (!active || event.type !== "message_end") return;
      if (event.message.role === "assistant") active.final = event.message;
      if (event.message.role === "user") active.final = undefined;
    });
    try {
      if (stopped()) return;
      await send();
      sent = true;
    } finally {
      off();
      const last = active;
      active = undefined;
      activate(null);
      await finish(last, sent);
    }
  }
  return { extension, run, owns: name => names.has(name),
    get preparing() { return preparing; },
    canQueue: client => client ? !!active && sameService(client) : !active,
    dequeued(client) { if (active && sameService(client)) active.next = client; },
  };
}
