import {
  ARCHIVE_GREP, ARCHIVE_EXPAND, ARCHIVE_VERSION, ARCHIVE_DETAILS_KEY, SPILL_ID_RE,
  waitForArchiveCopy, readSpillSlice, pruneOrphanSpills,
} from "./session-archive-files.mjs";
import { createSessionArchiveIndex, resolveActiveBranch } from "./session-archive-index.mjs";
import { handleToolResultSpill } from "./tool-spill.mjs";
import { effectiveProfile, toolSelection } from "./session-capabilities.mjs";

export { ARCHIVE_GREP, ARCHIVE_EXPAND, ARCHIVE_VERSION, ARCHIVE_DETAILS_KEY };
export const DEFAULT_ARCHIVE_QUOTA = 6;
const archives = new WeakMap();
const QUOTA_TYPE = "umeko-archive-quota-base";
const names = [ARCHIVE_GREP, ARCHIVE_EXPAND];
const restricted = value => value && (value.cowork || value.globalCoordinator || value.pluginSessionPolicy ||
  value.isolatedContext || value.imChannel || value.sideWorker || value.safeMode || value.terminalOwned ||
  value.externalPi || value.isSubagent || value.childSession || value.minimal || value.toolset === "minimal" ||
  value.capabilityMode === "minimal" || value.toolsetMode === "minimal");

export function isArchiveEnabled({config, session, currentRun} = {}) {
  return !!config?.dataDir && !!session?.sessionManager?.getSessionFile?.() &&
    !restricted(config) && !restricted(config.agent) && !restricted(session) && !currentRun?.imExternal &&
    effectiveProfile(config.piCapabilities).base !== "minimal" &&
    names.every(name => toolSelection(config.piCapabilities, {name, source:"native"}));
}

function callCount(entries) {
  const calls = new Set();
  for (const {message, id} of entries) {
    if (message?.role === "toolResult" && message.toolName === "codemode") {
      for (const call of message.nestedCalls?.calls ?? [])
        if (names.includes(call.name) && call.status === "ok") calls.add(call.id);
    }
    if (message?.role === "toolResult" && names.includes(message.toolName) &&
        !(message.isError === true && message.details?.archiveExecuted === undefined) &&
        message.details?.archiveExecuted !== false) calls.add(message.toolCallId || id);
  }
  return calls.size;
}

function response(value, executed = true) {
  return {content: [{type: "text", text: JSON.stringify(value)}], details: {archiveExecuted: executed}};
}

export function createSessionArchive({config, sessionManager, getSession = () => ({sessionManager}),
    getCurrentRun = () => undefined, onTree = () => {}, maxCalls, freshQuota = false}) {
  const sessionFile = sessionManager.getSessionFile();
  const sessionId = sessionManager.getSessionId();
  const quota = [maxCalls, config.agent?.compaction?.archiveMaxCalls, DEFAULT_ARCHIVE_QUOTA]
    .find(n => Number.isSafeInteger(n) && n > 0);
  // The full tree is loaded once. Navigating to a sibling never rewinds this counter.
  const entries = sessionManager.getEntries();
  const marker = entries.findLast(e => e.type === "custom" && e.customType === QUOTA_TYPE &&
    e.data?.version === 1 && e.data.sessionId === sessionId && Number.isSafeInteger(e.data.baselineCalls));
  const count = callCount(entries);
  const baselineCalls = freshQuota || !marker ? count : marker.data.baselineCalls;
  if (freshQuota || !marker) sessionManager.appendCustomEntry(QUOTA_TYPE, {version:1, baselineCalls, sessionId});
  let used = Math.max(0, count - baselineCalls);
  const activeSpillIds = new Set();
  let index, closed = false, inFlight = 0, pruneOnClose = true;
  const available = () => !closed && sessionManager.getSessionFile() === sessionFile &&
    isArchiveEnabled({config, session:getSession(), currentRun:getCurrentRun()});
  const getIndex = () => index ??= createSessionArchiveIndex({dataDir:config.dataDir});
  function invalidate() {
    index?.close();
    index = undefined;
  }
  async function close(permanent = true) {
    if (permanent) closed = true;
    invalidate();
    if (pruneOnClose && sessionFile && sessionManager.getSessionFile() === sessionFile && !inFlight && !activeSpillIds.size) {
      try { await pruneOrphanSpills(sessionFile, sessionManager.getEntries(), activeSpillIds); }
      catch { /* Idle cleanup must not block session switching. */ }
    }
  }
  async function execute(query) {
    if (!available()) return response({ok:false, code:"archive_unavailable"}, false);
    try { await waitForArchiveCopy(sessionManager); }
    catch { return response({ok:false, code:"archive_copy_failed"}, false); }
    if (!available()) return response({ok:false, code:"archive_unavailable"}, false);
    // Reserve synchronously and retain completed calls even before Pi appends a parallel batch.
    if (used >= quota) return response({ok:false, code:"archive_quota_exhausted", remainingCalls:0,
      message:"Session archive recall budget exhausted."}, false);
    const remainingCalls = quota - ++used;
    inFlight++;
    try {
      const {error, ...result} = await query();
      return response({...result, remainingCalls});
    } catch {
      return response({ok:false, code:"archive_error", remainingCalls});
    } finally { inFlight--; }
  }
  const service = {
    available, close, invalidate,
    skipPruneOnClose() { pruneOnClose = false; },
    resolveArchiveRef(message) {
      if (!message || names.includes(message.toolName)) return;
      const id = message.toolCallId ?? message.tool_call_id;
      const entry = sessionManager.getBranch().findLast(e => e.message?.role === "toolResult" &&
        (e.message === message || (id && e.message.toolCallId === id) || e.id === message.entryId));
      if (!entry) return;
      const row = resolveActiveBranch(sessionManager).find(r => r.entryId === entry.id);
      if (row) return {entryId:row.entryId, spillId:row.spillRef?.spillId};
    },
    grep({query, scope="all", limit=8, maxTokens=1200} = {}) {
      return execute(async () => {
        if (typeof query !== "string" || !query.trim()) return {ok:false, code:"invalid_arguments"};
        const {hits = [], ...result} = await getIndex().grep({sessionManager, query, scope, limit, maxTokens});
        return {...result, results:hits, truncated:!!result.truncated, partial:!!result.partial || hits.some(h => h.partialIndexed)};
      });
    },
    expand(args = {}, nested = false) {
      return execute(async () => {
        const {spillId, fromEntryId, toEntryId, maxTokens=2048} = args;
        if (spillId !== undefined) {
          if (typeof spillId !== "string" || !SPILL_ID_RE.test(spillId)) return {ok:false, code:"invalid_arguments"};
          if (!resolveActiveBranch(sessionManager).some(row => row.spillRef?.spillId === spillId))
            return {ok:false, code:"not_in_branch"};
          const page = await readSpillSlice({...args, sessionFile, maxTokens, jsonBudget:args.json && nested});
          if (!args.json || !page.ok) return page;
          if (page.hasMore || page.actualStartByte !== 0 || page.actualEndByte !== page.totalBytes)
            return {ok:false, code:"partial_json", message:"Use json:true with a complete spill in codemode (up to 1 MiB), or omit json and read byte slices."};
          try {
            let value = JSON.parse(page.content);
            if (typeof value === "string" && /^\s*[[{]/.test(value)) {
              try { value = JSON.parse(value); } catch { /* a literal JSON string */ }
            }
            return {...page, content:value};
          } catch {
            return {ok:false, code:"invalid_json", message:"Spill is not JSON. Omit json to read plain text."};
          }
        }
        if (fromEntryId) return getIndex().expandEntries({sessionManager, fromEntryId, toEntryId, maxTokens});
        return {ok:false, code:"invalid_arguments", message:"Provide spillId or fromEntryId."};
      });
    },
    onToolResult(event) {
      if (!available()) return;
      const active = getSession().getActiveToolNames();
      if (names.every(name => active.includes(name)))
        return handleToolResultSpill(event, {enabled:true, sessionFile, sessionManager, activeSpillIds});
    },
    onSessionTree() { invalidate(); onTree(); },
  };
  archives.set(sessionManager, service);
  return service;
}

function makeParameters(Type) {
  return {
    grep: Type.Object({
      query: Type.String(), scope: Type.Optional(Type.Union([
        Type.Literal("all"), Type.Literal("compacted"), Type.Literal("conversation"), Type.Literal("tool_outputs"),
      ])),
      limit: Type.Optional(Type.Integer({ minimum: 1, maximum: 20 })), maxTokens: Type.Optional(Type.Integer({ minimum: 128, maximum: 4096 })),
    }, {additionalProperties:false}),
    expand: Type.Object({
      json: Type.Optional(Type.Boolean()),
      fromEntryId: Type.Optional(Type.String()), toEntryId: Type.Optional(Type.String()), spillId: Type.Optional(Type.String()),
      startLine: Type.Optional(Type.Integer({ minimum: 1 })), lineCount: Type.Optional(Type.Integer({ minimum: 1 })),
      query: Type.Optional(Type.String()), contextLines: Type.Optional(Type.Integer({ minimum: 0 })),
      byteOffset: Type.Optional(Type.Integer({ minimum: 0 })), maxTokens: Type.Optional(Type.Integer({ minimum: 128, maximum: 4096 })),
    }, {additionalProperties:false}),
  };
}

export function createArchiveExtension(service, Type) {
  const factory = pi => {
    // The same service and quota back both model and codemode calls.
    const parents = new Set(), codemodeCalls = new Set();
    pi.on("tool_call", event => {
      if (!event.parentToolCallId && event.toolName === "codemode") parents.add(event.toolCallId);
      if (names.includes(event.toolName) && event.parentToolCallId) {
        if (!parents.has(event.parentToolCallId)) return {block:true, reason:"Archive access requires the model or codemode."};
        codemodeCalls.add(event.toolCallId);
      }
    });
    pi.on("tool_result", event => {
      parents.delete(event.toolCallId);
      codemodeCalls.delete(event.toolCallId);
    });
    pi.on("agent_end", () => { parents.clear(); codemodeCalls.clear(); });
    const structured = async result => {
      const reply = await result;
      return {...reply, structuredContent:JSON.parse(reply.content[0].text)};
    };
    const outputSchema = Type.Object({ok:Type.Boolean()}, {additionalProperties:true});
    const parameters = makeParameters(Type);
    pi.registerTool({ name: ARCHIVE_GREP, label: "Search session archive", description: "Search this conversation and archived tool outputs. Use plain text, then expand an entry or spill handle.",
      exposure: "direct", outputSchema, annotations: { readOnlyHint: true, destructiveHint: false }, parameters: parameters.grep,
      async execute(_id, args) { return structured(service.grep(args)); } });
    pi.registerTool({ name: ARCHIVE_EXPAND, label: "Expand session archive", description: "Retrieve a passage by fromEntryId (optionally through toEntryId) or spillId. Use byteOffset for long lines. In codemode use (await tools.session_archive_expand({spillId,json:true})).content to process a complete JSON spill up to 1 MiB.",
      exposure: "direct", outputSchema, annotations: { readOnlyHint: true, destructiveHint: false }, parameters: parameters.expand,
      async execute(_id, args) { return structured(service.expand(args, codemodeCalls.has(_id))); } });
    pi.on("tool_result", event => service.onToolResult(event));
    pi.on("session_tree", () => service.onSessionTree());
    pi.on("session_shutdown", event => service.close(event.reason !== "reload"));
    pi.on("session_before_switch", () => service.invalidate());
  };
  return {name:"umeko-session-archive", hidden:true, replaceable:false, factory};
}

export function getSessionArchive(sessionManager) {
  return archives.get(sessionManager);
}
