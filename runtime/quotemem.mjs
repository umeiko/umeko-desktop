// QuoteMem is optional. Resolve the SDK from the same verified bundle as
// the running service, only for opted-in desktop turns.
import { randomUUID } from "node:crypto";
import { dirname, join } from "node:path";
import { pathToFileURL } from "node:url";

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

function forgetPreview(plan, zh) {
  const text = (cn, en) => zh ? cn : en;
  const lines = [];
  function list(rows, heading, unnamed = 0) {
    const count = (rows?.length || 0) + unnamed;
    if (!count) return;
    lines.push(heading + " (" + count + ")");
    for (const row of rows || []) {
      const statement = typeof row === "string" ? row : row.statement ?? JSON.stringify(row);
      const whole = row.bundled ? text("（整条删除，含其他细节）", " (whole memory, including other details)") : "";
      lines.push("• " + statement + whole);
    }
    if (unnamed) lines.push(text("其中未列出内容的条数", "Without a visible statement") + " " + unnamed);
  }
  if (plan.conversation) {
    const { messages, memories_forgotten, memories_kept } = plan.conversation;
    lines.push(text(`此对话共 ${messages} 条消息，删除 ${memories_forgotten} 条记忆，保留 ${memories_kept} 条。`,
      `Conversation with ${messages} messages. Remove ${memories_forgotten} memories and keep ${memories_kept}.`));
  }
  list(plan.to_forget, text("将遗忘的记忆", "Memories to forget"));
  list(plan.sentences_to_forget, text("将移除的原句", "Sentences to remove"));
  list(plan.also_forgotten, text("同时遗忘的关联记忆", "Also forgotten"), plan.also_forgotten_unnamed);
  list(plan.may_become_unreadable, text("可能无法再读取", "May become unreadable"), plan.may_become_unreadable_unnamed);
  list(plan.kept_without_these_quotes, text("保留记忆，移除本次引用", "Kept without these quotes"));
  list(plan.kept, text("仍会保留", "Kept"));
  list(plan.other_candidates, text("其他候选，不删除", "Other matches kept"));
  if (plan.photo_fates?.length) {
    lines.push(text("涉及的照片", "Photos affected") + " (" + plan.photo_fates.length + ")");
    const outcomes = {
      deleted: text("永久删除整张照片", "Permanently delete photo"),
      review: text("需要复核", "Needs review"),
      untagged: text("移除标签", "Remove tags"),
    };
    for (const photo of plan.photo_fates) {
      const fate = outcomes[photo.fate] ?? photo.fate;
      lines.push(`• ${photo.item_id} · ${new Date(photo.added_ms).toLocaleDateString(zh ? "zh-CN" : "en-US")} · ${photo.w}×${photo.h} · ${fate}`);
      if (photo.removed_tags?.length) list(photo.removed_tags, text("移除标签", "Tags removed"));
    }
  }
  if (plan.photo_notice) lines.push(plan.photo_notice);
  if (!lines.length) return JSON.stringify(plan, null, 2);
  lines.push(text("遗忘不会删除聊天记录。以后再次提到这些内容时，可能重新保存。",
    "Chat history stays. If you say this again, it may be saved again."));
  return lines.join("\n");
}

export function createQuoteMemory({
  open = connect, warn = () => {}, onInjection = () => {}, language = () => "en",
} = {}) {
  let active, connection, api;
  const names = new Set();

  async function close() {
    const previous = connection;
    connection = undefined;
    if (!previous) return;
    try {
      if (previous.pending) previous.pending.then(tools => tools?.mcp.close()).catch(() => warn());
      await previous.tools?.mcp.close();
    } catch { warn(); }
    try { await previous.memory.end({ session: previous.session }); } catch { warn(); }
  }

  function registerTools(definitions) {
    for (const { name, description, inputSchema, annotations } of definitions) {
      if (!name.startsWith("quotemem_")) continue;
      api.registerTool({ name, label: annotations?.title || name, description, parameters: inputSchema,
        annotations, exposure: "model-only", defaultActive: false, executionMode: "sequential",
        async execute(_id, args, signal, _update, ctx) {
          const turn = active;
          const owner = turn?.owner;
          const allowed = () => owner && owner === connection && turn === active &&
            owner.session === ctx.sessionManager.getSessionId() && !turn.cancelled() &&
            !signal?.aborted && owner.tools?.definitions.some(tool => tool.name === name);
          if (!allowed()) throw new Error("QuoteMem unavailable");
          if (annotations?.destructiveHint || name === "quotemem_forget_confirm") {
            const preview = owner.preview;
            const title = language() === "zh" ? "确认遗忘" : "Confirm forget";
            if (!preview || preview.token !== args.token || !ctx.hasUI ||
                !await ctx.ui.confirm(title, preview.text, { signal }) || !allowed())
              throw new Error("Forget not confirmed");
          }
          if (name === "quotemem_forget_prepare") owner.preview = undefined;
          const result = await owner.tools.mcp.callTool(name, args, { signal, timeoutMs: 600000 });
          if (result.isError) throw new Error(result.content[0]?.text || "QuoteMem unavailable");
          if (!allowed()) throw new Error("QuoteMem unavailable");
          if (name === "quotemem_forget_prepare") {
            const { token, ...preview } = JSON.parse(result.content[0].text);
            owner.preview = token && { token, text: forgetPreview(preview, language() === "zh") };
          }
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

  async function enableTools(owner) {
    if (owner.pending) {
      let timer;
      try {
        const ready = await Promise.race([owner.pending, new Promise(resolve => {
          timer = setTimeout(() => resolve(false), Math.max(0, owner.until - Date.now()));
        })]);
        if (ready !== false) {
          owner.pending = undefined;
          if (ready) {
            owner.tools = ready;
            registerTools(ready.definitions);
          }
        }
      } catch { warn(); }
      finally { clearTimeout(timer); }
    }
    activate(owner);
  }

  function extension(pi) {
    api = pi;
    pi.on("context", (event, ctx) => {
      if (!active?.context || active.session !== ctx.sessionManager.getSessionId()) return;
      // Pi rebuilds this array on tool calls. Keep the note out of the transcript and capture.
      const messages = event.messages.slice();
      const index = messages.findLastIndex(message => message.role === "user");
      if (index < 0) return;
      const timestamp = messages[index].timestamp;
      messages.splice(index, 0, { role: "custom", customType: "umeko-quotemem",
        content: active.context, display: false, timestamp: Date.now() });
      // Context is rebuilt for tool calls. Report the original user turn only
      // once, including a delayed receipt that arrived alongside recall.
      if (active.report && timestamp) {
        active.report = false;
        onInjection({ kind: active.kind, sessionId: active.session, timestamp, context: active.context,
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

  async function run(client, session, cancelled, send) {
    if (!client?.text || !client.hooks || !client.data || !/^http:\/\/127\.0\.0\.1:\d+$/.test(client.url)) {
      await close();
      return send();
    }
    const id = session.sessionManager.getSessionId();
    const turn = { session: id, turn: randomUUID() };
    let memory, context, kind, receipts;
    try {
      let fresh = false;
      if (connection?.url !== client.url || connection.instance !== client.instance ||
          connection.data !== client.data ||
          connection.hooks !== client.hooks || connection.session !== id) {
        await close();
        const opened = await open(client);
        connection = { url: client.url, instance: client.instance, data: client.data, hooks: client.hooks, session: id,
          memory: opened.memory, forgetHeader: opened.forgetHeader, toolsFor: opened.tools };
        fresh = true;
      }
      // Start alongside recall. Keep a slow connection for the next turn, retry a failed one.
      if (connection.toolsFor && !connection.pending && !connection.tools) {
        const owner = connection;
        owner.until = Date.now() + 400;
        // A timeout may arrive after this turn stopped waiting.
        owner.pending = owner.toolsFor(id).catch(() => { owner.pending = undefined; });
      }
      memory = connection.memory;
      if (fresh) await memory.sessionStarted?.({ session: id });
      ({ context, kind, receipts } = await memory.prompt({ ...turn, text: client.text }));
    } catch {
      warn();
      if (!cancelled()) return send();
      return;
    }
    let final, completed = false;
    if (receipts?.length || connection.forgetHeader && context?.startsWith(connection.forgetHeader)) kind = "forget";
    active = { owner: connection, cancelled, session: id, context, kind, receipts,
      report: kind === "recall" || kind === "forget" };
    const off = session.subscribe(event => {
      if (event.type !== "message_end") return;
      if (event.message.role === "assistant") final = event.message;
      if (event.message.role === "user") final = undefined;
    });
    try {
      if (cancelled()) return;
      await enableTools(connection);
      if (cancelled()) return;
      await send();
      completed = !cancelled() && final?.stopReason === "stop";
    } finally {
      off();
      active = undefined;
      activate(null);
      const text = completed && Array.isArray(final.content) ? final.content.filter(part => part.type === "text").map(part => part.text).join("\n") : "";
      try { await memory.reply({ ...turn, text, completed }); }
      catch { warn(); }
    }
  }
  return { extension, run, owns: name => names.has(name) };
}
