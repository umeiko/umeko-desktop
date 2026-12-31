// Execution and lifecycle belong to unmodified @gotgenes/pi-subagents.
// This adapter translates its public events/snapshots into existing tool rows.
import { AsyncLocalStorage } from "node:async_hooks";
import { Type } from "typebox";
import { createJiti } from "jiti";
import { fileURLToPath } from "node:url";
import { join } from "node:path";
import { existsSync, readFileSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { createInputQueue } from "./input-queue.mjs";
import { visibleText as textOf } from "./visible-text.mjs";
import { clipText, toolPreview } from "./tool-spill.mjs";
import { chatboxItems } from "./chatbox.mjs";
import { isMcpTool, restoredMcpToolsKey } from "./mcp-connection-pool.mjs";
import { isContextOverflow, isRetryableAssistantError } from "@earendil-works/pi-ai/compat";

const channels = ["created", "started", "resuming", "completed", "failed", "resumed", "update", "steered", "compacted"];
const active = new Set(["queued", "running"]);
const terminal = new Set(["completed", "stopped", "aborted", "error"]);
const notificationText = text => text.replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;");
const sessionHook = Symbol.for("umeko:subagent-session");
const boundedArgs = args => {
  const json = JSON.stringify(args || {});
  return json.length <= 16384 ? args || {} : {preview:clipText(json,8192),truncated:true};
};

function modelSelectionHelp(message, args, ctx) {
  if (!args.model || !/(?:model not found|unknown model|invalid model|no model registry available)/i.test(message)) return;
  const models = [...new Map((ctx.modelRegistry?.getAvailable?.() || []).map(model=>[
    `${model.provider}/${model.id}`, {provider:model.provider,id:model.id,name:model.name || model.id,model:`${model.provider}/${model.id}`}])).values()]
    .sort((a,b)=>a.model.localeCompare(b.model));
  const reason = message.split(/\n\nAvailable models:/i)[0];
  const explanation = models.length
    ? `Umeko 统一包装了模型和供应商。model 参数请使用以下完整调用名称，不要使用设置中的原供应商 ID。\n可用供应商：${[...new Set(models.map(model=>model.provider))].join(", ")}\n可用模型（直接填入 model）：\n${models.map(model=>`- ${JSON.stringify(model.model)} · ${model.name}`).join("\n")}\n例如：${JSON.stringify({model:models[0].model})}。不需要指定模型时可省略 model。`
    : "当前没有可用模型，请先在 Umeko 中配置供应商、凭据和模型。";
  return {text:reason+"\n\n"+explanation,models};
}

// Bound the live snapshot crossing JSONL/QML. Complete transcripts remain in
// native files and are paged by the desktop when the child is not streaming.
export function childMessages(session, {limit=32768, tail=false} = {}) {
  const source = session.messages || [];
  const pending = session.agent?.state?.pendingToolCalls;
  const rows = [], tools = new Map();
  let budget = 512 * 1024, clipped = false;
  const take = value => {
    value = String(value || "");
    const result = clipText(value, Math.min(limit, budget), tail);
    clipped ||= result.length < value.length;
    budget -= result.length;
    return result;
  };
  for (const message of source.slice(-200)) {
    if (!budget) break;
    if (message.role === "toolResult") {
      const tool = tools.get(message.toolCallId);
      if (tool) Object.assign(tool, {state:message.isError ? "error" : "done", result:take(textOf(message.content)),
        media:chatboxItems(tool.name, message)});
      continue;
    }
    if (!["user", "assistant"].includes(message.role)) continue;
    const content = typeof message.content === "string" ? [{type:"text",text:message.content}] : message.content || [];
    const row = {role:message.role, text:take(textOf(content)), timestamp:message.timestamp,
      error:message.stopReason === "error", stopReason:message.stopReason || ""};
    if (row.error) row.errorMessage = take(message.errorMessage);
    const thinking = take(content.filter(item => item.type === "thinking").map(item => item.thinking || "").join("\n"));
    if (thinking) row.thinking = thinking;
    for (const call of content.filter(item => item.type === "toolCall")) {
      const tool = {id:call.id, name:call.name, arguments:boundedArgs(call.arguments), path:"", state:pending?.has(call.id) ? "running" : "interrupted", result:""};
      tools.set(call.id,tool); (row.tools ||= []).push(tool);
    }
    rows.push(row);
  }
  return {messages:rows, truncated:source.length > 200 || budget <= 0 || clipped};
}

function childEvent(event) {
  const message = event.message;
  if (event.type === "message_start" && ["user", "assistant"].includes(message?.role))
    return {type:message.role === "user" ? "user_start" : "assistant_start", text:clipText(typeof message.content === "string" ? message.content : textOf(message.content), 131072, true),timestamp:message.timestamp};
  if (event.type === "message_update") {
    const update = event.assistantMessageEvent;
    if (["text_delta","thinking_delta"].includes(update?.type)) return {type:update.type === "text_delta" ? "delta" : "thinking_delta",text:update.delta};
  }
  if (event.type === "message_end" && message?.role === "assistant")
    return {type:"message",text:clipText(textOf(message.content), 131072, true),
      thinking:clipText((message.content || []).filter(item=>item.type==="thinking").map(item=>item.thinking || "").join("\n"), 131072, true),
      error:message.stopReason === "error",errorMessage:message.stopReason === "error" ? message.errorMessage || "" : "",stopReason:message.stopReason,timestamp:message.timestamp};
  if (event.type.startsWith("tool_execution_")) return {type:"tool",id:event.toolCallId,name:event.toolName,args:boundedArgs(event.args),
    state:event.type === "tool_execution_end" ? event.isError ? "error" : "done" : "running",
    media:event.type === "tool_execution_end" ? chatboxItems(event.toolName, {...event.result,isError:event.isError}) : undefined,
    mcp:event.type === "tool_execution_end" && isMcpTool(event.toolName) ? event.result?.details?.umekoMcp : undefined,
    result:event.type === "tool_execution_end" ? toolPreview(event.result?.content) : undefined};
}

function resumeCard(id, args, state, child) {
  return {
    id, resumeCall: true,
    type: child?.type || args.subagent_type || "general-purpose",
    task: clipText(String(args.prompt || child?.task || ""), 2000),
    status: child?.status || ({ running: "running", done: "completed", error: "error" })[state] || "stopped",
    ...(child?.avatarSlot !== undefined ? { avatarSlot: child.avatarSlot } : {}),
    ...(child?.character ? { character: child.character } : {}),
  };
}

export function projectSubagents(branch, messages) {
  const owners = new Map(messages.filter(row => row.role === "assistant").map(row => [row.entryId, row]));
  const calls = new Map();
  for (const entry of branch) {
    if (entry.type !== "message" || entry.message?.role !== "assistant") continue;
    if (!Array.isArray(entry.message.content)) continue;
    for (const call of entry.message.content) if (call.type === "toolCall") calls.set(call.id, entry.id);
  }
  const callOwner = id => {
    if (typeof id !== "string") return;
    if (calls.has(id)) return calls.get(id);
    // code_execution's nested subagent calls retain the outer tool-call prefix.
    return [...calls.keys()].filter(call => id.startsWith(call + "/"))
      .sort((a, b) => b.length - a.length).map(call => calls.get(call))[0];
  };
  const continuations = new Map(branch.filter(entry => entry.type === "custom" &&
    entry.customType === "umeko-subagent-link" && entry.data?.version === 1 &&
    typeof entry.data.toolCallId === "string" && typeof entry.data.subagentId === "string" &&
    entry.data.subagentId.startsWith("subagent:")).map(entry => [entry.data.toolCallId, entry.data.subagentId]));
  const launches = new Set();
  const children = new Map();
  let previousAssistant;
  for (const entry of branch) {
    if (entry.type === "message" && entry.message?.role === "assistant") {
      previousAssistant = owners.get(entry.id);
      continue;
    }
    const data = entry.data, snapshot = data?.tool;
    if (entry.type !== "custom" || entry.customType !== "umeko-subagent" || data?.version !== 1 ||
        snapshot?.name !== "subagent" || typeof snapshot.id !== "string" ||
        !snapshot.subagent || typeof snapshot.subagent !== "object") continue;
    let child = children.get(snapshot.id);
    if (!child) {
      const ownerId = data.ownerEntryId || callOwner(data.toolCallId);
      const owner = ownerId ? owners.get(ownerId) : previousAssistant;
      if (!owner) continue;
      const tools = owner.tools ||= [];
      const position = tools.findIndex(tool => tool.id === data.toolCallId);
      child = {};
      children.set(snapshot.id, child);
      tools.splice(position < 0 ? tools.length : position, 0, child);
    }
    Object.assign(child, snapshot, { arguments: { ...snapshot.arguments }, subagent: { ...snapshot.subagent },
      path: snapshot.path || "" });
    if (typeof data.toolCallId === "string") launches.add(data.toolCallId);
  }
  for (const row of messages) if (row.tools) row.tools = row.tools.filter(tool => {
    if (tool.name !== "subagent") return true;
    const target = continuations.get(tool.id);
    if (target) {
      tool.subagent = resumeCard(target.slice("subagent:".length), tool.arguments || {}, tool.state);
      return true;
    }
    return !launches.has(tool.id) || children.has(tool.id);
  });
  return messages;
}

// Finished tool results on the child's active branch. Compaction keeps earlier
// entries as ancestors, so this matches the package's lifetime tool counter.
// A kill during a write can leave an incomplete final line; it is skipped.
export function childToolUses(file) {
  let text;
  try { text = readFileSync(file, "utf8"); } catch { return 0; }
  const parents = new Map(), results = new Set();
  let leaf;
  for (const line of text.split("\n")) {
    if (!line.trim()) continue;
    let entry;
    try { entry = JSON.parse(line); } catch { continue; }
    if (!entry || entry.type === "session" || typeof entry.id !== "string") continue;
    parents.set(entry.id, entry.parentId);
    leaf = entry.id;
    if (entry.type === "message" && entry.message?.role === "toolResult") results.add(entry.id);
  }
  let count = 0;
  for (const seen = new Set(); leaf && !seen.has(leaf); leaf = parents.get(leaf)) {
    seen.add(leaf);
    if (results.has(leaf)) count++;
  }
  return count;
}

export function subagentTool(previous, channel, event, record = {}, invocation = {}) {
  const old = previous?.subagent || {};
  const continuing = channel === "resuming";
  const terminalStatus = ["stopped", "aborted"].includes(record.status) ? record.status
    : ["stopped", "aborted"].includes(event.status) ? event.status : "error";
  const status = continuing ? (record.status === "queued" ? "queued" : "running") : channel === "started" ? "running"
    : channel === "failed" ? terminalStatus
    : record.status || event.status || (channel === "completed" || channel === "resumed" ? "completed" : old.status || "queued");
  const subagent = {
    ...old, id: event.id, type: event.type || record.type || old.type || invocation.subagent_type || "general-purpose",
    ...(invocation.execution_target && !old.executionTarget ? {executionTarget:invocation.execution_target} : {}),
    task: clipText(String(old.task || invocation.prompt || record.description || event.description || ""), 2000),
    status, isBackground: record.isBackground ?? event.isBackground ?? old.isBackground ?? !!invocation.run_in_background,
    toolUses: record.toolUses ?? event.toolUses ?? old.toolUses ?? 0,
    activity: event.activity ?? event.message ?? (continuing ? "Continuing" : old.activity || ""),
    continued: continuing || old.continued || false,
    result: active.has(status) ? "" : clipText(String(record.result ?? event.result ?? old.result ?? ""), 8192),
    error: active.has(status) ? "" : clipText(String(record.error ?? event.error ?? old.error ?? ""), 8192),
    outputFile: record.outputFile || old.outputFile || "",
    startedAt: record.startedAt || old.startedAt || Date.now(),
    completedAt: record.completedAt || (active.has(status) ? undefined : old.completedAt),
    avatarSlot: old.avatarSlot,
    turnBudget: record.turnBudget || old.turnBudget,
    ...(record.reopenedFromDisk ? { reopenedFromDisk: true, pendingQuestion: record.pendingQuestion } : {}),
  };
  return {
    id: "subagent:" + event.id, name: "subagent", path: "",
    arguments: { type: subagent.type, task: subagent.task, mode: subagent.isBackground ? "background" : "foreground",
      ...(subagent.executionTarget ? {execution_target:subagent.executionTarget} : {}) },
    state: active.has(status) ? "running" : status === "error" ? "error" : ["aborted", "stopped"].includes(status) ? "interrupted" : "done",
    result: subagent.error || subagent.result, subagent,
  };
}

// Foreground delegation normally passes the tool's cancellation signal to the
// child. On desktop Stop or priority-send interrupt, release only the parent's
// wait. Native child events still update the panel and transcript, while the
// old tool call finishes cleanly so the main turn can move on.
async function waitForChild(parent, signal, onUpdate, start, { getAgentId, onDetachedComplete } = {}) {
  if (!parent || !signal) return start(signal, onUpdate);
  signal.throwIfAborted();
  const child = new AbortController();
  let detach;
  let detachedReason = "";
  const stopped = new Promise(resolve => { detach = resolve; });
  const cancel = () => {
    const agentId = getAgentId?.();
    const idPrefix = agentId ? `Agent ID: ${agentId}\n\n` : "";
    if (parent.cancelled) {
      detachedReason = "cancelled";
      detach({content: [{type: "text", text: `${idPrefix}Main turn stopped waiting. The subagent continues independently.`}]});
    } else if (parent.interrupted) {
      detachedReason = "interrupted";
      detach({content: [{type: "text", text: `${idPrefix}Main turn moved on to handle a new user message. The subagent continues independently in the background.`}]});
    } else child.abort(signal.reason);
  };
  signal.addEventListener("abort", cancel, {once:true});
  try {
    const work = start(child.signal, onUpdate && (progress => {
      if (!signal.aborted) onUpdate(progress);
    }));
    // Keep detached child failures from turning into unhandled rejections,
    // and announce completion when a foreground child was detached by steer.
    work.then(
      result => {
        if (detachedReason === "interrupted" && !parent.cancelled) {
          onDetachedComplete?.({ agentId: getAgentId?.(), result });
        }
      },
      error => {
        if (detachedReason === "interrupted" && !parent.cancelled) {
          onDetachedComplete?.({ agentId: getAgentId?.(), error });
        }
      },
    );
    return await Promise.race([work, stopped]);
  } finally {
    signal.removeEventListener("abort", cancel);
  }
}

export function createSubagentExtension({ emit, loadPackage, restoreSession, resolveModel, streamMaxRetries,
  getParentRun, getCowork, getAdmission, gatewayRecovery, childSessionCreated, childSessionFinished } = {}) {
  const calls = new AsyncLocalStorage();
  const rows = new Map();
  const parentRuns = new Map();
  const sessions = new Map(), contexts = new Map(), restoring = new Map();
  const modelSelections = new Map();
  const pendingSessions = new Set(), observed = new Set();
  const compacting = new Set(), loadingChildren = new Map(), restoredChildren = new Set();
  let api, getService, timer, unbind = [], watching = "", hook, generation = 0, resumeTools;
  const admissionKey = Symbol.for("umeko:desktop-subagent-admission");
  let admissionHook, admissionLife;
  const waitingActivity = new Map();
  let resolveMcpTools;

  function publishUsage(id) {
    if (watching !== id) return;
    const session = sessions.get(id)?.session, row = rows.get(id)?.tool.subagent;
    const busy = compacting.has(id) || active.has(row?.status) || !!session?.isStreaming || !!session?.isCompacting;
    const context = contexts.get(id);
    const model = session?.model?.id || context?.model || "";
    const selection = modelSelections.get(id) || {model, effort:session?.thinkingLevel || context?.thinkingLevel || "off"};
    emit({type:"subagent_usage",id,busy,selection,compactAvailable:!busy && (!!session || !!restoreSession && !!row?.outputFile),
      usage:{tokens:null,contextWindow:null,percent:null,...(globalThis[Symbol.for("umeko:compaction")]?.usage(session) ?? session?.getContextUsage?.()),model}});
  }
  function publishContext(id) {
    const observed = sessions.get(id), session = observed?.session;
    if (watching !== id) return;
    observed?.queue.publish();
    const row = rows.get(id)?.tool.subagent;
    const file = session?.sessionManager.getSessionFile() || row?.outputFile || "";
    // The native transcript is the same source read by the main chat. JSONL
    // events below carry only the live overlay, not a truncated history copy.
    const partial=session?.agent?.state?.streamingMessage;
    const live=partial?.role === "assistant" ? childMessages({messages:[partial],agent:session.agent},{limit:131072,tail:true}) : {messages:[],truncated:false};
    const compaction=observed?.compactionRow?.();if(compaction)live.messages.unshift(compaction);
    emit({type:"subagent_context",id,retry:observed?.retryState(),...(file && existsSync(file)
      ? {file,leafId:session?.sessionManager.getLeafId?.() || "",live:live.messages,truncated:live.truncated}
      : session ? childMessages(session) : {messages:[]})});
    publishUsage(id);
  }
  function restoreContext(id) {
    const context = contexts.get(id);
    const selection = modelSelections.get(id);
    return selection ? { ...context, model: selection.model } : context;
  }
  async function childSession(id) {
    if (sessions.has(id)) return sessions.get(id).session;
    if (loadingChildren.has(id)) return loadingChildren.get(id);
    const row=rows.get(id)?.tool.subagent, token=generation;
    if (!restoreSession || !row?.outputFile) throw new Error("没有可加载的原生子代理会话文件。");
    const work=(async()=>{
      const session=await restoreSession(row,restoreContext(id),[]);
      if (token!==generation) { await session.dispose?.(); throw new Error("子代理会话已切换。"); }
      observe(session,{},id);restoredChildren.add(id);
      for (const old of [...restoredChildren]) {
        if (restoredChildren.size<=3) break;
        if (old===id || old===watching || compacting.has(old) || active.has(rows.get(old)?.tool.subagent.status)) continue;
        const entry=sessions.get(old);entry?.unsubscribe();sessions.delete(old);restoredChildren.delete(old);await entry?.session.dispose?.();
      }
      return session;
    })();
    loadingChildren.set(id,work);
    try { return await work; } finally { if(loadingChildren.get(id)===work)loadingChildren.delete(id); }
  }
  function observe(session, options = {}, explicitId) {
    const invocation = calls.getStore();
    if (invocation?.batch && invocation.args.subagent_type === "Explore") {
      session.setActiveToolsByName(session.getActiveToolNames().filter(name => ["read", "grep", "find", "ls", "symbol_outline", "find_references"].includes(name)));
    }
    let id = explicitId || calls.getStore()?.agentId;
    if(id && sessions.get(id)?.session === session)return;
    const identify = () => id ||= getService?.()?.listAgents?.().find(row => row.outputFile === session.sessionManager.getSessionFile())?.id
      || [...rows.values()].find(row => row.tool.subagent.outputFile === session.sessionManager.getSessionFile())?.tool.subagent.id;
    let prompting=false, compaction, compactionRow, retryState={}, retryTimer, retryAssistant=false;
    const project = event => { if (identify() && watching === id) emit({type:"subagent_event",id,event}); };
    const retry = state => { retryState = state; project({type:"network_retry",...state}); };
    const recovery = gatewayRecovery?.bind(session, {retry, emit:project,
      publishMessage:message => project(childEvent({type:"message_end",message}))});
    const originalPayload = session.agent?.onPayload;
    const originalPrepareRequest = session.agent?.prepareRequest;
    let appliedSelection;
    const applySelection = async selection => {
      if (selection !== appliedSelection || session.model?.id !== selection.model) {
        const model = resolveModel(selection.model);
        if (!model) throw new Error("子智能体选用的模型已不在供应商配置中。");
        if (session.model?.id !== model.id) await session.setModel(model);
        const maxRetries = streamMaxRetries?.(selection.model);
        if (maxRetries !== undefined) {
          const retry = session.settingsManager.getSettings().retry;
          session.settingsManager.applyOverrides({ retry: { ...retry, maxRetries } });
        }
        appliedSelection = selection;
        publishUsage(id);
      }
    };
    const prepareRequest = async (request, signal) => {
      const selection = modelSelections.get(identify());
      if (!selection || signal?.aborted) return originalPrepareRequest?.(request, signal) ?? request;
      await applySelection(selection);
      const selectedRequest = { ...request, model: session.model };
      return originalPrepareRequest?.(selectedRequest, signal) ?? selectedRequest;
    };
    const configurePayload = async (payload, model) => {
      const original = await originalPayload?.(payload, model) ?? payload;
      const result = { ...original, _umeko_auxiliary: true };
      if (appliedSelection) {
        result._umeko_reasoning_effort = appliedSelection.effort;
        if (appliedSelection.effort === "off") delete result.reasoning_effort;
        else result.reasoning_effort = appliedSelection.effort;
      }
      if (recovery?.inFlight) result._umeko_gateway_continuation = true;
      return result;
    };
    if (resolveModel) session.agent.prepareRequest = prepareRequest;
    if (session.agent) session.agent.onPayload = configurePayload;
    const {policy,controller} = globalThis[Symbol.for("umeko:compaction")]?.bind(session,
      ()=>publishUsage(identify()),event=>project(event),()=>{
        const selection=modelSelections.get(identify());
        return selection?.model===session.model?.id ? selection?.effort : "";
      }) ?? {};
    const detachPolicy = controller ? session.subscribe(event=>controller.observeEvent(event)) : undefined;
    const queue=createInputQueue({getSession:()=>session,isRunning:()=>prompting || !session.isIdle,
      onQueue:(_steering,_followUp,items)=>{if (identify()) emit({type:"subagent_queue",id,items});},
      onEdited:item=>{if (identify()) emit({type:"subagent_queue_edited",id,item});},
      onReturned:items=>{if (identify()) emit({type:"subagent_queue_returned",id,items});}});
    const nativePrompt=session.prompt.bind(session);
    const prompt=async(text,promptOptions)=>{
      if (prompting || session.isStreaming) return nativePrompt(text,promptOptions);
      prompting=true;
      try {
        await queue.run({text,options:promptOptions},item=>nativePrompt(item.text,
          {...promptOptions,...item.options,images:item.images ?? item.options?.images ?? promptOptions?.images}));
      } finally {
        await queue.chain;
        if (queue.items.length || queue.hasInterrupts) queue.returnQueue();
        prompting=false;
      }
    };
    session.prompt=prompt;
    const attach = () => {
      if (!identify() || sessions.get(id)?.session === session) return;
      sessions.get(id)?.unsubscribe();
      const metadata = {systemPrompt:session.systemPrompt, tools:session.getActiveToolNames(),
        model:session.model?.id,thinkingLevel:session.thinkingLevel,cwd:session.sessionManager.getCwd()};
      const mcpTools = Array.isArray(options.tools) ? options.tools.filter(isMcpTool)
        : session[restoredMcpToolsKey] || contexts.get(id)?.mcpTools;
      if (mcpTools) metadata.mcpTools = mcpTools;
      contexts.set(id,metadata);
      api?.appendEntry("umeko-subagent-context",{version:1,id,context:metadata});
      sessions.set(id,{session,queue,applySelection,unsubscribe:cleanup,retryState:()=>retryState,compactionRow:()=>compaction?compactionRow:undefined,failCompaction:error=>{
        if(compaction)finishCompaction({errorMessage:error.message});
      }});
      pendingSessions.delete(attach);
      const row = rows.get(id);
      if (row) update("progress",{id},{...row.tool.subagent,outputFile:session.sessionManager.getSessionFile()});
      publishContext(id);
    };
    const receipt = value => {
      if (value.state !== "running") value = {...value,...policy?.details()};
      const entryId=session.sessionManager.appendCustomEntry("umeko-compaction",value);
      compactionRow={role:"assistant",text:"",customType:"umeko-compaction",entryId,timestamp:Date.now(),compaction:{...value}};
      if(watching===id)emit({type:"subagent_event",id,event:{type:"compaction_event",entryId,timestamp:Date.now(),...value}});
    };
    const startCompaction = reason => {
      compaction={version:2,eventId:crypto.randomUUID(),state:"running",mode:reason==="manual"?"manual":"auto",before:session.getContextUsage()?.tokens ?? null,after:null,afterEstimated:true,summary:"",error:""};
      receipt(compaction);
    };
    const finishCompaction = event => {
      if(!compaction)startCompaction(event.reason);
      const success=!!event.result && !event.aborted;
      receipt({...compaction,state:success?"success":"failure",before:event.result?.tokensBefore ?? compaction.before,
        after:event.result?.estimatedTokensAfter ?? null,summary:success?event.result.summary || "":"",error:success?"":event.errorMessage || (event.aborted?"Compaction cancelled":"Compaction failed")});
      compaction=undefined;
    };
    const unsubscribe = session.subscribe(event => {
      attach();
      const recovering = recovery?.observe(event);
      if (!id) return;
      if (event.type==="queue_update") queue.sync(event.steering,event.followUp);
      if(event.type==="compaction_start")startCompaction(event.reason);
      if(event.type==="compaction_end")finishCompaction(event);
      if (["message_end","agent_end","compaction_start","compaction_end"].includes(event.type)) publishUsage(id);
      const message = event.message;
      const starting = event.type === "message_start" && message?.role === "assistant";
      if (event.type === "auto_retry_start") {
        retryAssistant = true;
        clearTimeout(retryTimer);
        retry({active:true,waiting:true,attempt:event.attempt,maxAttempts:event.maxAttempts,delayMs:event.delayMs,startedAt:Date.now()});
        retryTimer = setTimeout(() => retry({...retryState,waiting:false}), event.delayMs);
      }
      if ((starting || event.type === "auto_retry_end") && retryState.active) {
        clearTimeout(retryTimer);
        retry({active:false});
      }
      const maxRetries = session.settingsManager?.getRetrySettings?.()?.maxRetries;
      const willRetry = event.type === "message_end" && session.autoRetryEnabled && session.retryAttempt < maxRetries &&
        isRetryableAssistantError(message) && !isContextOverflow(message, session.model?.contextWindow || 128000);
      const projected = !recovering && !willRetry && childEvent(event);
      if (projected) project(starting ? {...projected,retry:retryAssistant} : projected);
      if (starting || event.type === "auto_retry_end") retryAssistant = false;
      if (["tool_execution_start","tool_execution_end"].includes(event.type)) {
        const row = rows.get(id);
        if (row) update("progress",{id,activity:event.toolName + " · " + clipText(String(event.args?.path || event.args?.command || ""), 160)},
          restoring.has(id) ? {...row.tool.subagent,toolUses:row.tool.subagent.toolUses + (event.type === "tool_execution_end" ? 1 : 0)} : undefined);
      }
    });
    let cleaned=false;
    const cleanup=()=>{
      if (cleaned) return;
      cleaned=true; observed.delete(cleanup);
      unsubscribe(); queue.cancel();
      clearTimeout(retryTimer);
      recovery?.close();
      detachPolicy?.();
      controller?.dispose();
      policy?.dispose();
      if (session.agent?.onPayload === configurePayload) session.agent.onPayload = originalPayload;
      if (session.agent?.prepareRequest === prepareRequest) session.agent.prepareRequest = originalPrepareRequest;
      if (session.prompt===prompt) session.prompt=nativePrompt;
    };
    observed.add(cleanup);
    pendingSessions.add(attach);
    attach();
  }

  function hydrate(branch = []) {
    for (const entry of branch) {
      if (entry.type !== "custom") continue;
      if (entry.customType === "umeko-subagent-context" && entry.data?.version === 1) contexts.set(entry.data.id,entry.data.context);
      if (entry.customType === "umeko-subagent-model" && entry.data?.version === 1) {
        const { id, model, effort } = entry.data;
        if (typeof id === "string" && typeof model === "string" && typeof effort === "string")
          modelSelections.set(id, { model, effort });
      }
      const tool = entry.customType === "umeko-subagent" && entry.data?.version === 1 && entry.data.tool;
      if (tool?.subagent?.id) rows.set(tool.subagent.id,{tool:structuredClone(tool),toolCallId:entry.data.toolCallId,ownerEntryId:entry.data.ownerEntryId});
    }
    for (const entry of branch) if (entry.type === "custom" && entry.customType === "subagents:record" && entry.data?.id && rows.has(entry.data.id)) {
      const child = rows.get(entry.data.id).tool.subagent;
      if (!child.outputFile && entry.data.outputFile) child.outputFile = entry.data.outputFile;
    }
    for (const [id,row] of rows) if (active.has(row.tool.subagent.status) && !getService?.()?.getRecord(id)) {
      const child = row.tool.subagent;
      row.tool.state = "interrupted"; child.status = "stopped";
      // The parent keeps durable transitions only. After a kill, the child's own
      // transcript is the record of the calls that finished.
      if (child.outputFile) child.toolUses = Math.max(child.toolUses || 0, childToolUses(child.outputFile));
    }
    emit({type:"subagents",agents:[...rows.values()].map(row=>row.tool.subagent)});
  }

  function ensureSlot(id) {
    const old = rows.get(id)?.tool.subagent.avatarSlot;
    if (Number.isInteger(old) && old >= 0 && old < 4) return old;
    const counts = [0,0,0,0];
    for (const row of rows.values()) if (active.has(row.tool.subagent.status)) counts[row.tool.subagent.avatarSlot || 0]++;
    return counts.indexOf(Math.min(...counts));
  }

  function waitForNativeChildDisposal(session, signal) {
    const id = session.sessionManager.getSessionId();
    return new Promise((resolve, reject) => {
      let timer;
      const stop = api.events.on("subagents:child:disposed", event => {
        if (event.sessionId === id) settle();
      });
      const abort = () => settle(signal.reason);
      const settle = error => {
        clearTimeout(timer);
        stop();
        signal.removeEventListener("abort", abort);
        if (error) reject(error);
        else resolve();
      };
      timer = setTimeout(() => settle(new Error("原子代理会话尚未释放，请稍后再试。")), 10_000);
      if (signal.aborted) abort();
      else signal.addEventListener("abort", abort, { once: true });
    });
  }

  function startSavedChild(id, text, { signal, isBackground = false, scope, onUpdate, onSettled } = {}) {
    const row = rows.get(id)?.tool.subagent;
    if (!restoreSession || !row?.outputFile) throw new Error("没有可继续的原生子代理会话文件。");
    if (active.has(row.status) || restoring.has(id) || compacting.has(id))
      throw new Error("子代理正在运行、排队或压缩上下文。");
    signal?.throwIfAborted();
    const cancellation = new AbortController(), token = generation;
    const resumeSignal = signal ? AbortSignal.any([signal, cancellation.signal]) : cancellation.signal;
    const run = { cancellation, collectors: 0 };
    restoring.set(id, run);
    update("resuming", { id }, { ...row, status: "queued", isBackground, reopenedFromDisk: true,
      pendingQuestion: undefined, completedAt: undefined }, scope);

    let session, question, latest;
    const current = () => token === generation && restoring.get(id) === run;
    const abort = () => { if (session) void Promise.resolve().then(() => session.abort()).catch(() => {}); };
    const finish = (status, result = "", error = "") => {
      if (!current()) return;
      const completed = { ...rows.get(id).tool.subagent, status, result, error,
        pendingQuestion: status === "completed" ? question : undefined, completedAt: Date.now() };
      update(status === "error" ? "failed" : status === "completed" ? "completed" : "progress", { id, activity: "" }, completed, scope);
      return rows.get(id).tool.subagent;
    };
    const work = async () => {
      // Sidebar browsing may have opened a copy without the turn's ask/update tools.
      await loadingChildren.get(id)?.catch(() => {});
      if (!current() || resumeSignal.aborted) return;
      const cached = sessions.get(id);
      if (cached && !restoredChildren.has(id) && getService?.()?.getRecord(id)?.resumeRefusal === "session-released") {
        // Retention marks the record released before its native shutdown handlers finish.
        await waitForNativeChildDisposal(cached.session, resumeSignal);
      } else if (cached) {
        cached.unsubscribe();
        sessions.delete(id);
        restoredChildren.delete(id);
        await cached.session.dispose?.();
      }
      if (!current() || resumeSignal.aborted) return;
      const report = message => {
        if (!current() || resumeSignal.aborted) return;
        update("progress", { id, activity: message });
        api.sendMessage?.({ customType: "subagent-update", content: `Subagent ${id}: ${message}`, display: true }, { triggerTurn: false });
      };
      session = await restoreSession(row, restoreContext(id), resumeTools?.(message => {
        question = clipText(message, 8192);
        report(message);
      }, report) || []);
      if (!current() || resumeSignal.aborted) return;
      observe(session, {}, id);
      update("started", { id, activity: "" }, { ...rows.get(id).tool.subagent, status: "running" }, scope);
      let turns = 0;
      const ceiling = row.turnBudget?.maxTurns;
      const unsubscribe = session.subscribe(event => {
        if (event.type === "message_end" && event.message?.role === "assistant") latest = event.message;
        if (event.type === "turn_end" && ceiling && ++turns >= ceiling && event.toolResults?.length) abort();
      });
      if (onUpdate) onUpdate(savedChildResult(rows.get(id).tool.subagent));
      resumeSignal.addEventListener("abort", abort, { once: true });
      try {
        if (!resumeSignal.aborted) await session.prompt(text);
      } finally {
        resumeSignal.removeEventListener("abort", abort);
        unsubscribe();
      }
    };
    run.completion = (async () => {
      try {
        const admission = getAdmission?.();
        if (admission && admissionLife) {
          await admission.run({ signal: AbortSignal.any([resumeSignal, admissionLife.signal]), onWaiting: () => {
            if (current()) update("progress", { id, activity: "同会话补充已排队" });
          } }, work);
        } else await work();
        if (resumeSignal.aborted || !session) return finish("stopped");
        if (latest?.stopReason === "error") return finish("error", "", latest.errorMessage || "子代理执行失败。");
        return finish("completed", textOf(latest?.content));
      } catch (error) {
        return resumeSignal.aborted ? finish("stopped") : finish("error", "", error.message);
      } finally {
        if (current() && session && sessions.get(id)?.session === session) {
          sessions.get(id)?.unsubscribe();
          sessions.delete(id);
        }
        try { await session?.dispose?.(); }
        catch (error) { if (current()) emit({ type: "notice", message: error.message }); }
        finally { if (current()) restoring.delete(id); }
      }
    })().then(outcome => {
      if (outcome && token === generation && !run.collectors && onSettled) {
        try { onSettled(outcome); }
        catch (error) { emit({ type: "notice", message: error.message }); }
      }
      return outcome;
    });
    return run.completion;
  }

  function savedChildResult(row) {
    const text = [`Agent ID: ${row.id}`, `Status: ${row.status}`,
      row.error || row.result, row.pendingQuestion && `The subagent asks: ${row.pendingQuestion}`,
      row.pendingQuestion && "Answer by calling subagent with resume set to this agent ID.",
      !active.has(row.status) && row.outputFile && `Transcript: ${row.outputFile}`].filter(Boolean).join("\n\n");
    return { content: [{ type: "text", text }], isError: row.status === "error",
      details: { agentId: row.id, status: row.status, toolUses: row.toolUses } };
  }

  async function savedChildOutcome(args, signal) {
    const id = args.agent_id;
    const run = restoring.get(id);
    const row = rows.get(id)?.tool.subagent;
    if (!row) throw new Error("当前会话中没有这个子代理。");
    if (!run || !active.has(row.status) || args.wait !== true || signal?.aborted) return row;
    const timeout = args.timeout === undefined ? null : Math.ceil(args.timeout * 1000);
    if (timeout !== null && (!Number.isFinite(timeout) || timeout <= 0 || timeout > 2_147_483_647))
      throw new Error("等待超时必须为正数，且不能超过 2147483.647 秒。");
    let timer, notify;
    run.collectors++;
    try {
      const interrupted = new Promise(resolve => {
        notify = () => resolve(undefined);
        if (signal?.aborted) notify();
        else signal?.addEventListener("abort", notify, { once: true });
        if (timeout !== null) timer = setTimeout(notify, timeout);
      });
      return (await Promise.race([run.completion, interrupted])) || rows.get(id)?.tool.subagent || row;
    } finally {
      run.collectors--;
      clearTimeout(timer);
      signal?.removeEventListener("abort", notify);
    }
  }

  async function command(input) {
    const {action,id} = input;
    const reply = (ok, message = "") => emit({type:"subagent_command",requestId:input.requestId,id,action,ok,message});
    try {
      if (action === "unwatch") { watching = ""; return; }
      const row = rows.get(id);
      if (!row) throw new Error("当前会话中没有这个子代理。");
      if (action === "watch") {
        watching = id; publishContext(id);
        if (!input.skipRestore && !active.has(row.tool.subagent.status) && !sessions.has(id) && restoreSession && row.tool.subagent.outputFile)
          void childSession(id).then(()=>publishUsage(id)).catch(()=>{});
        return;
      }
      const service = getService?.(), live = service?.getRecord(id);
      const observed=sessions.get(id);
      if (action === "set-model") {
        const { model, effort } = input;
        if (typeof model !== "string" || !resolveModel?.(model) || typeof effort !== "string" ||
            !/^[^\s\x00-\x1f\x7f]{1,64}$/u.test(effort)) throw new Error("请选择可用模型和思考强度。");
        const previous = modelSelections.get(id);
        if (previous?.model !== model || previous.effort !== effort) {
          api.appendEntry("umeko-subagent-model", { version: 1, id, model, effort });
          modelSelections.set(id, { model, effort });
        }
        publishUsage(id);
        reply(true); return;
      }
      if (["edit-queue","delete-queue","steer-queued","promote-queue"].includes(action)) {
        if (!observed) throw new Error("这个子代理的输入队列已不可用。");
        await observed.queue.submit({type:action,id:input.queueId});
        reply(true); return;
      }
      if (action === "stop") {
        observed?.queue.cancel();
        if (restoring.has(id)) restoring.get(id).cancellation.abort();
        else if (!service?.abort(id)) throw new Error("这个子代理已经停止。");
        reply(true); return;
      }
      if (action === "compact") {
        if (active.has(row.tool.subagent.status) || compacting.has(id)) throw new Error("请在子代理当前任务结束后压缩上下文。");
        compacting.add(id);publishUsage(id);
        let session;
        try {
          session=await childSession(id);
          if (session.isStreaming || session.isCompacting) throw new Error("子代理正在工作，请稍后压缩上下文。");
          // Pi's compact() bypasses prepareRequest. A resident child can still
          // have the previous model when its next action is a manual summary.
          const selection=modelSelections.get(id);
          if (selection) {
            const current=sessions.get(id);
            if (current?.session!==session) throw new Error("子代理会话已切换。");
            await current.applySelection(selection);
            if (sessions.get(id)!==current || modelSelections.get(id)!==selection || session.model?.id!==selection.model)
              throw new Error("子代理模型已变化，请重新压缩。");
          }
          await session.compact();reply(true);publishContext(id);
        } catch(error) {sessions.get(id)?.failCompaction(error);publishContext(id);throw error;} finally {compacting.delete(id);publishUsage(id);}
        return;
      }
      if (action !== "send") throw new Error("未知的子代理操作。");
      const text = String(input.text || "").trim();
      if (!text || text.length > 65536) throw new Error("请输入消息，长度不得超过 64K 字符。");
      if (row.tool.subagent.status === "running") {
        if (!observed) throw new Error("暂时无法连接子代理的输入队列，请稍后重试。");
        await observed.queue.submit({type:input.mode==="interrupt" ? "steer" : input.mode==="steering" ? "native-steer" : "follow-up",
          text,messageId:input.messageId || input.requestId});
        reply(true); return;
      }
      if (active.has(row.tool.subagent.status)) throw new Error("子代理正在排队，请在开始运行后发送指引。");
      const slot = ensureSlot(id);
      if (live && !live.resumeRefusal) {
        const work = service.resume(id,text,{claimOutcome:true});
        reply(true);
        void work.then(outcome => { if (outcome.kind === "refused") reply(false,"无法继续子代理：" + outcome.reason); }).catch(error=>reply(false,error.message));
        return;
      }
      void startSavedChild(id, text, { isBackground: row.tool.subagent.isBackground });
      reply(true);
    } catch (error) { reply(false,error.message); }
  }

  function saveSnapshot({ tool, toolCallId, ownerEntryId }) {
    api?.appendEntry("umeko-subagent", { version: 1, tool, toolCallId, ownerEntryId });
  }

  function dispose({ persistInterrupted = false } = {}) {
    if (persistInterrupted) {
      for (const [id, row] of rows) {
        const { subagent } = row.tool;
        if (!active.has(subagent.status)) continue;
        const record = restoring.has(id) ? subagent : getService?.()?.getRecord(id) ?? subagent;
        const status = record.status || subagent.status;
        const tool = subagentTool(row.tool, "progress", { id }, { ...record, status: active.has(status) ? "stopped" : status });
        try { saveSnapshot({ ...row, tool }); }
        catch (error) { emit({ type: "notice", message: error.message }); }
      }
    }
    generation++;
    admissionLife?.abort();
    if (globalThis[admissionKey] === admissionHook) delete globalThis[admissionKey];
    admissionLife = admissionHook = undefined;
    waitingActivity.clear();
    for (const { cancellation } of restoring.values()) cancellation.abort();
    restoring.clear();
    for (const unsubscribe of observed) unsubscribe();
    observed.clear(); pendingSessions.clear();
    for (const id of restoredChildren) void sessions.get(id)?.session.dispose?.();
    restoredChildren.clear();loadingChildren.clear();compacting.clear();
    sessions.clear(); contexts.clear(); modelSelections.clear(); watching = "";
    if (globalThis[sessionHook] === hook) delete globalThis[sessionHook];
    clearInterval(timer); timer = undefined;
    for (const stop of unbind.splice(0)) stop();
    rows.clear();
    parentRuns.clear();
  }
  function update(channel, event, snapshot, scope = calls.getStore()) {
    if (!event?.id) return;
    const previous = rows.get(event.id);
    if (scope) scope.agentId = event.id;
    if (scope?.parentRun) parentRuns.set(event.id, scope.parentRun);
    const record = snapshot ?? (restoring.has(event.id) ? previous?.tool.subagent : getService?.()?.getRecord(event.id)) ?? {};
    let continuation = previous?.continuation;
    if (channel === "resuming") continuation = scope?.toolCallId && previous
      ? { id: scope.toolCallId, args: scope.args || {} } : undefined;
    if (channel === "resuming" && scope?.toolCallId) {
      api?.appendEntry("umeko-subagent-link", { version: 1, toolCallId: scope.toolCallId,
        subagentId: "subagent:" + event.id });
    }
    const tool = subagentTool(previous?.tool, channel, event, record, scope?.args);
    if (tool.subagent.status === "queued" && waitingActivity.has(event.id)) tool.subagent.activity = waitingActivity.get(event.id).label;
    const role = getCowork?.()?.subagents?.find(row => row.id === tool.subagent.type);
    if (role) {
      tool.subagent.profileName = role.name;
      tool.subagent.character ??= role.character || "";
    }
    if (channel === "resuming") tool.subagent.avatarSlot = ensureSlot(event.id);
    if (!Number.isInteger(tool.subagent.avatarSlot)) tool.subagent.avatarSlot = ensureSlot(event.id);
    if (record.avatarSlot !== undefined) tool.subagent.avatarSlot = record.avatarSlot;
    const owner = previous?.toolCallId || scope?.toolCallId;
    if (previous?.continuation === continuation && JSON.stringify(previous?.tool) === JSON.stringify(tool)) return;
    const ownerEntryId = previous?.ownerEntryId || scope?.ownerEntryId;
    const row = { tool, toolCallId: owner, ownerEntryId,
      continuation: active.has(tool.subagent.status) ? continuation : undefined };
    rows.set(event.id, row);
    const before = previous?.tool.subagent;
    const after = tool.subagent;
    if (!before || before.status !== after.status || before.isBackground !== after.isBackground ||
        before.outputFile !== after.outputFile || before.result !== after.result || before.error !== after.error ||
        before.completedAt !== after.completedAt) {
      saveSnapshot(row);
    }
    emit({ type: "tool", id: tool.id, toolCallId: owner, name: tool.name, args: tool.arguments,
      state: tool.state, result: tool.result, subagent: tool.subagent });
    if (continuation && (continuation !== previous?.continuation || previous.tool.state !== tool.state)) {
      emit({ type: "tool", id: continuation.id, name: tool.name, args: boundedArgs(continuation.args),
        state: tool.state, result: tool.result, subagent: resumeCard(event.id, continuation.args, tool.state, tool.subagent) });
    }
    for (const attach of [...pendingSessions]) attach();
    if (active.has(before?.status) && terminal.has(tool.subagent.status)) {
      const id = sessions.get(event.id)?.session.sessionManager.getSessionId();
      if (id) childSessionFinished?.(id);
    }
    if (tool.state === "running" && !timer) {
      // Public background snapshots expose counters, deliberately not partial text.
      // Match the package widget's self-driven observation without a terminal UI.
      timer = setInterval(() => {
        const service = getService?.();
        for (const [id, row] of rows) if (row.tool.state === "running" && !restoring.has(id)) {
          const record = service?.getRecord(id);
          if (record) update("progress", { id }, record, undefined);
        }
        if (![...rows.values()].some(row => row.tool.state === "running")) {
          clearInterval(timer); timer = undefined;
        }
      }, 250);
      timer.unref?.();
    }
  }

  async function extension(pi, { worktrees = false, batch, localAccess } = {}) {
    dispose(); api = pi;
    hook = (session,options) => observe(session,options);
    globalThis[sessionHook] = hook;
    const admission = getAdmission?.();
    if (admission) {
      admissionLife = new AbortController();
      const life = admissionLife.signal;
      admissionHook = ({id, signal, foreground, resume}, work) => {
        const scope = calls.getStore();
        const waiting = {label:resume ? "同会话补充已排队" : foreground ? "前台执行等待并发名额" : "后台执行等待并发名额"};
        const clearWaiting = () => { if (waitingActivity.get(id) === waiting) waitingActivity.delete(id); };
        return admission.run({signal: AbortSignal.any([signal, life]), onWaiting: () => {
          waitingActivity.set(id,waiting);
          const record = getService?.()?.getRecord(id);
          if (record?.status === "queued") update("progress", {id, activity:waiting.label}, record, scope);
        }}, async () => {
          if (scope?.batch) scope.admitted = true;
          clearWaiting();
          const record = getService?.()?.getRecord(id);
          if (record?.status === "queued" && rows.has(id)) update("progress", {id, activity:""}, record, scope);
          await work();
        }).finally(clearWaiting);
      };
      globalThis[admissionKey] = admissionHook;
    }
    const loaded = loadPackage ? await loadPackage() : await (async () => {
      // Keep generated TypeScript cache out of the signed/read-only app bundle.
      const cowork = getCowork?.();
      const cache = join(process.env.PI_CODING_AGENT_DIR || join(homedir(),".pi","agent"),"cache",cowork ? "umeko-cowork-subagents" : "umeko-subagents");
      const jiti = createJiti(import.meta.url, { moduleCache: false, tryNative: false, fsCache:cache,
        alias: { "#src/settings": fileURLToPath(new URL("./subagent-settings.mjs", import.meta.url)),
          "#src/config/default-agents": fileURLToPath(new URL("./subagent-defaults.mjs", import.meta.url)),
          ...(cowork ? { "#src/config/custom-agents": fileURLToPath(new URL("./cowork-subagents.mjs", import.meta.url)) } : {}),
          "@earendil-works/pi-coding-agent": fileURLToPath(new URL("./subagent-sdk.mjs", import.meta.url)) } });
      const root = new URL("../", import.meta.resolve("@gotgenes/pi-subagents"));
      const factory = await jiti.import(fileURLToPath(new URL("index.ts", root)), { default: true });
      const service = await jiti.import("@gotgenes/pi-subagents");
      const { AskParentTool } = await jiti.import(fileURLToPath(new URL("session/ask-parent-tool.ts",root)));
      const { NotifyParentTool } = await jiti.import(fileURLToPath(new URL("session/notify-parent-tool.ts",root)));
      let availableMcpTools;
      if (!cowork) {
        const { loadCustomAgents } = await jiti.import(fileURLToPath(new URL("config/custom-agents.ts", root)));
        const { AgentTypeRegistry } = await jiti.import(fileURLToPath(new URL("config/agent-types.ts", root)));
        const { expandMcpToolPatterns } = await jiti.import(fileURLToPath(new URL("session/mcp-tool-patterns.ts", root)));
        availableMcpTools = (type, cwd, candidates) => {
          if (typeof type !== "string") return [];
          const registry = new AgentTypeRegistry(() => loadCustomAgents(cwd));
          if (!registry.isValidType(type)) return [];
          const declared = registry.getToolNamesForType(type);
          const allowed = new Set(expandMcpToolPatterns(declared, candidates).toolNames);
          return candidates.filter(name => allowed.has(name));
        };
      }
      const worktreeFactory = worktrees
        ? await jiti.import(fileURLToPath(import.meta.resolve("@gotgenes/pi-subagents-worktrees")), { default: true })
        : undefined;
      return { factory, worktreeFactory, availableMcpTools, getService: service.getSubagentsService,
        resumeTools:(ask, notify = ask)=>[new AskParentTool(ask).toToolDefinition(),new NotifyParentTool(notify).toToolDefinition()] };
    })();
    getService = loaded.getService;
    resumeTools = loaded.resumeTools;
    resolveMcpTools = loaded.availableMcpTools;
    for (const channel of channels) unbind.push(pi.events.on("subagents:" + channel, event => update(channel, event)));
    if (childSessionCreated) unbind.push(pi.events.on("subagents:child:session-created", childSessionCreated));
    unbind.push(pi.events.on("subagents:child:disposed", event => {
      for (const [id,entry] of sessions) if (entry.session.sessionManager.getSessionId() === event.sessionId) {
        entry.unsubscribe(); observed.delete(entry.unsubscribe); sessions.delete(id); publishContext(id);
      }
      return childSessionFinished?.(event.sessionId);
    }));
    pi.on("session_before_switch", () => dispose({ persistInterrupted: true }));
    pi.on("session_shutdown", () => dispose({ persistInterrupted: true }));
    pi.on("session_start", (_event,ctx) => hydrate(ctx.sessionManager?.getBranch()));
    let nativeTool;
    await loaded.factory(new Proxy(pi, {
      get(target, property) {
        // The desktop exposes delegation through natural language, not new commands.
        if (property === "registerCommand") return () => {};
        if (property === "sendMessage") return (message, options) => {
          if (options?.triggerTurn && parentRuns.get(message.details?.id)?.cancelled) return;
          return target.sendMessage?.(message, options);
        };
        if (property !== "registerTool") return target[property];
        return tool => {
          if (tool.name === "get_subagent_result") {
            return target.registerTool({ ...tool, async execute(toolCallId, args, signal, onUpdate, ctx) {
              if (rows.get(args.agent_id)?.tool.subagent.reopenedFromDisk) {
                return savedChildResult(await savedChildOutcome(args, signal));
              }
              return tool.execute(toolCallId, args, signal, onUpdate, ctx);
            } });
          }
          if (tool.name === "steer_subagent") {
            return target.registerTool({ ...tool, async execute(toolCallId, args, signal, onUpdate, ctx) {
              const id = args.agent_id, child = sessions.get(id);
              if (restoring.has(id) && child && rows.get(id)?.tool.subagent.status === "running") {
                signal?.throwIfAborted();
                await child.queue.submit({ type: "native-steer", text: args.message, messageId: toolCallId });
                return { content: [{ type: "text", text: `Steering sent to agent ${id}.` }] };
              }
              return tool.execute(toolCallId, args, signal, onUpdate, ctx);
            } });
          }
          if (tool.name !== "subagent") return target.registerTool(tool);
          nativeTool = tool;
          const routing = localAccess ? {
            parameters: {...tool.parameters, properties:{...tool.parameters.properties,
              execution_target:Type.Optional(Type.Union(["inherit","remote","local"].map(value => Type.Literal(value)), {
                description:"New agent location: inherit (server), remote (same server) or local (desktop with access to the parent SSH project). Resume keeps the original location.",
              }))}},
            description:tool.description + " Use execution_target=local for desktop tasks instead of contacting an existing session.",
          } : {};
          target.registerTool({ ...tool, ...routing, execute: async (toolCallId, args, parentSignal, parentUpdate, ctx) => {
            const requested = args.execution_target ?? "inherit";
            const previousTarget = args.resume && rows.get(args.resume)?.tool.subagent.executionTarget;
            if (!["inherit","remote","local"].includes(requested) ||
                (!localAccess && (requested !== "inherit" || previousTarget === "local")) ||
                (args.resume && requested !== "inherit" && requested !== (previousTarget || "remote")))
              return {isError:true,content:[{type:"text",text:"Unavailable execution target. Resume keeps its original workspace."}]};
            if (localAccess) args = {...args, execution_target:previousTarget || (requested === "local" ? "local" : "remote")};
            const cowork = getCowork?.();
            const profile = cowork?.subagents?.find(row => row.id === args.subagent_type);
            if (cowork && !profile) return {isError:true, content:[{type:"text",text:"Select a subagent enabled for this coworker."}]};
            if (profile) args = {...args, inherit_context: profile.context === "chat"};
            const ownerEntryId = ctx.sessionManager?.getBranch().find(entry => entry.type === "message" &&
              Array.isArray(entry.message.content) && entry.message.content.some(block => block.type === "toolCall" && block.id === toolCallId))?.id;
            const scope = { toolCallId, args, ownerEntryId, parentRun:getParentRun?.() };
            if (args.execution_target === "local") {
              if (!args.resume && !getService?.()?.registerWorkspaceProvider)
                throw new Error("Local subagent workspace provider unavailable.");
              const cwd = await localAccess.childDirectory(parentSignal);
              scope.localRoute = {cwd, mutable:args.subagent_type === "general-purpose"};
            }
            const token = generation;
            return waitForChild(scope.parentRun, parentSignal, parentUpdate, (signal, onUpdate) => calls.run(scope, async () => {
              try {
                const stored = args.resume && rows.get(args.resume)?.tool.subagent;
                const live = stored && getService?.()?.getRecord(args.resume);
                if (stored && (!live || live.resumeRefusal === "session-released")) {
                  const text = String(args.prompt || "").trim();
                  if (!text || text.length > 65536) throw new Error("请输入消息，长度不得超过 64K 字符。");
                  const isBackground = args.run_in_background === true;
                  signal?.throwIfAborted();
                  const completion = startSavedChild(stored.id, text, { scope, isBackground,
                    onUpdate: isBackground ? undefined : onUpdate,
                    signal: isBackground ? undefined : signal,
                    ...(isBackground ? { onSettled: outcome => {
                      if (!scope.parentRun?.cancelled && outcome.status !== "stopped") api.sendMessage?.({
                        customType: "subagent-notification",
                        content: ["<task-notification>", `<task-id>${notificationText(outcome.id)}</task-id>`,
                          `<status>${outcome.status}</status>`,
                          `<result>${notificationText(clipText(outcome.pendingQuestion || outcome.error || outcome.result, 500))}</result>`,
                          "</task-notification>", "Use get_subagent_result to collect this subagent's outcome."].join("\n"),
                        display: true, details: { id: outcome.id },
                      }, { deliverAs: "followUp", triggerTurn: true });
                    } } : {}) });
                  if (isBackground) return savedChildResult(rows.get(stored.id).tool.subagent);
                  const result = await completion;
                  if (!result) throw new Error("子代理会话已切换。");
                  return savedChildResult(result);
                }
                let result = await tool.execute(toolCallId, args, signal, progress => {
                  onUpdate?.(progress);
                  const details = progress.details;
                  const id = details?.agentId || scope.agentId;
                  if (id) update("progress", { id, activity: details?.activity },
                    { ...getService?.()?.getRecord(id), toolUses: details?.toolUses }, scope);
                }, ctx);
                const guidance = result.isError && modelSelectionHelp(textOf(result.content), args, ctx);
                if (guidance) result = {...result, content:[{type:"text",text:guidance.text}],
                  details:{...result.details,availableModels:guidance.models}};
                // Invalid invocations can fail before the package creates an agent.
                if (!scope.agentId) emit({ type: "tool", name: "subagent", id: toolCallId,
                  args, state: result.isError ? "error" : "done", result: textOf(result.content) });
                return result;
              } catch (error) {
                const guidance = modelSelectionHelp(error.message || "",args,ctx);
                if (guidance) error.message = guidance.text;
                if (!scope.agentId) emit({ type: "tool", name: "subagent", id: toolCallId,
                  args, state: "error", result: error.message });
                throw error;
              }
            }), {
              getAgentId: () => scope.agentId || args.resume || "",
              onDetachedComplete: ({ agentId, result, error }) => {
                if (!agentId || token !== generation || scope.parentRun?.cancelled) return;
                const rec = getService?.()?.getRecord(agentId) || rows.get(agentId)?.tool.subagent;
                const status = rec?.status || (error || result?.isError ? "error" : "completed");
                if (status === "stopped" || status === "aborted") return;
                const summary = rec?.pendingQuestion || rec?.error || rec?.result
                  || (error ? String(error.message || error) : textOf(result?.content));
                api?.sendMessage?.({
                  customType: "subagent-notification",
                  content: [
                    "<task-notification>",
                    `<task-id>${notificationText(agentId)}</task-id>`,
                    `<status>${status}</status>`,
                    `<result>${notificationText(clipText(String(summary || ""), 500))}</result>`,
                    "</task-notification>",
                    "Use get_subagent_result to collect this subagent's outcome.",
                  ].join("\n"),
                  display: true,
                  details: { id: agentId },
                }, { deliverAs: "followUp", triggerTurn: true });
              },
            });
          } });
        };
      },
    }));
    const service = getService?.();
    getService = () => service;
    // The package has a single provider slot. Decorate the optional automatic
    // provider at registration so ordinary delegations keep their own policy.
    const register = service?.registerWorkspaceProvider;
    const route = fallback => register.call(service, {
      async prepare(context) {
        const scope = calls.getStore();
        if (scope?.localRoute) return {cwd:scope.localRoute.cwd, dispose() {}};
        if (!scope?.batch) return fallback?.prepare(context);
        if (!scope.admitted) throw new Error("Desktop admission required");
        scope.child = context.agentId;
        return {cwd:await scope.prepare(), dispose() {}};
      },
    });
    if (localAccess && register && !loaded.worktreeFactory) unbind.push(route());
    if (batch && admission && nativeTool && register) {
      batch.install(pi, async (toolCallId, slice, signal, ctx, prepare) => {
        const args = {subagent_type:slice.readOnly ? "Explore" : "general-purpose",
          description:slice.name, inherit_context:false, run_in_background:false,
          prompt:[slice.goal, "Repository-relative scope: " + JSON.stringify(slice.paths),
            slice.readOnly ? "Inspect only. Report findings." :
              "Edit only these paths in this checkout. Do not switch branches or merge. The host saves and checks your work."].join("\n")};
        const scope = {toolCallId, args, batch:true, prepare, parentRun:getParentRun?.()};
        const result = await calls.run(scope, () => nativeTool.execute(toolCallId, args, signal, undefined, ctx));
        return (scope.child && service.getRecord(scope.child)) || (scope.agentId && service.getRecord(scope.agentId)) ||
          {status:"error", error:textOf(result.content)};
      });
      if (!loaded.worktreeFactory && !localAccess) unbind.push(route());
    }
    if (loaded.worktreeFactory) {
      const path = join(process.env.PI_CODING_AGENT_DIR, "subagents-worktrees.json");
      try {
        writeFileSync(path, JSON.stringify({ worktreeAgents: ["general-purpose"] }, null, 2) + "\n", { flag: "wx" });
      } catch (error) {
        if (error.code !== "EEXIST") throw error;
      }
      const decorate = register && (localAccess || (batch && admission && nativeTool));
      if (decorate) service.registerWorkspaceProvider = route;
      try {
        loaded.worktreeFactory(new Proxy(pi, {
          get(target, name) { return name === "registerCommand" ? () => {} : target[name]; },
        }));
      } finally {
        if (decorate) service.registerWorkspaceProvider = register;
      }
    }
  }
  function loadedSessionCounts() {
    const counts = { running: 0, queued: 0, completed: 0, error: 0, stopped: 0 };
    for (const id of sessions.keys()) {
      const status = rows.get(id)?.tool.subagent.status;
      const key = status === "aborted" ? "stopped" : status;
      if (Object.hasOwn(counts, key)) counts[key]++;
    }
    return counts;
  }
  function allowedMcpTools(type, cwd, candidates) {
    return candidates.length ? resolveMcpTools?.(type, cwd, candidates) || [] : [];
  }
  const runningIds = () => [...rows.values()].map(row=>row.tool.subagent)
    .filter(row=>active.has(row.status)).map(row=>row.id);
  return { extension, dispose, command, hydrate, loadedSessionCounts, allowedMcpTools, runningIds,
    localRoute: () => calls.getStore()?.localRoute };
}
