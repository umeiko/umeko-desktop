import { randomUUID } from "node:crypto";
import { readFileSync } from "node:fs";
import { Type } from "typebox";

const readers = ["read", "grep", "find", "ls", "symbol_outline", "find_references"];
const toolName = "batch_plan";
const line = Type.String({minLength: 1, maxLength: 2048, pattern: "^[^\\x00-\\x1f]+$"});
const parameters = Type.Object({
  slices: Type.Array(Type.Object({
    name: line, goal: line, paths: Type.Array(line, {minItems: 1, maxItems: 100}),
    readOnly: Type.Boolean(), check: Type.Array(line, {maxItems: 64}),
  }), {minItems: 2, maxItems: 10}),
  parallel: Type.Optional(Type.Integer({minimum: 1, maximum: 10})),
});
const cell = text => String(text ?? "—").replaceAll("|", "\\|").replace(/[\r\n]/g, " ");
const statuses = {
  interrupted: "已中断", cancelled: "已取消", read: "只读完成", passed: "检查通过未合入",
  merged: "已合入", outside: "超出范围", failed: "失败", conflict: "冲突保留", paused: "外部变更暂停",
};

function table(rows, en) {
  return [en ? "| Slice | Status | Branch | Files | Check exit | Details |" : "| 切片 | 状态 | 分支 | 文件数 | 检查退出码 | 详情 |",
    "|---|---|---|---|---|---|", ...rows.map(row =>
      "| " + [row.name, en ? row.status : statuses[row.status], row.branch, row.count, row.check, row.detail]
        .map(cell).join(" | ") + " |")].join("\n");
}

export function createBatch({emit, ask, english}) {
  const pending = new Map();
  let active, launch;

  function request(action, data = {}) {
    const id = randomUUID();
    return new Promise((resolve, reject) => {
      pending.set(id, {resolve, reject});
      emit({type:"batch-request", id, action, ...data});
    });
  }
  function reply({id, value, error}) {
    const handler = pending.get(id);
    pending.delete(id);
    if (error) handler?.reject(new Error(error));
    else handler?.resolve(value);
  }

  async function prompt(session, text, options) {
    if (!options.expandPromptTemplates || !/^\/batch(?:\s|$)/.test(text)) return session.prompt(text, options);
    const tools = session.getActiveToolNames();
    if (!text.slice(6).trim()) throw new Error("/batch <goal>");
    if (active || !launch || !tools.includes("subagent") || !session.getAllTools().some(t => t.name === toolName))
      throw new Error("Batch requires a local desktop session with subagents enabled.");
    const {repository, cwd} = await request("inspect");
    const skill = readFileSync(new URL("./skills/batch/SKILL.md", import.meta.url), "utf8");
    active = {skill: skill + "\nRepository: " + repository + "\nSession directory: " + cwd};
    try {
      session.setActiveToolsByName([...tools.filter(t => readers.includes(t)), toolName]);
      return await session.prompt(text, {...options, expandPromptTemplates:false});
    } finally {
      if (active?.result) emit({type:"batch_result", text:active.result});
      active = undefined;
      session.setActiveToolsByName(tools);
    }
  }

  function install(pi, worker) {
    launch = worker;
    pi.on("session_shutdown", () => { launch = undefined; active = undefined; });
    pi.on("before_agent_start", event => active ? {systemPrompt:event.systemPrompt + "\n" + active.skill} : undefined);
    pi.on("tool_call", event => {
      if (active && !readers.includes(event.toolName) && event.toolName !== toolName)
        return {block:true, reason:"Batch planning is read-only."};
    });
    pi.registerTool({name:toolName, label:"/batch", exposure:"model-only", parameters, description:"Submit a /batch plan for desktop approval.",
      async execute(id, args, signal, update, ctx) {
        const turn = active;
        if (!turn || turn.busy || turn.done) throw new Error("No pending /batch request");
        turn.busy = true;
        try {
          const slices = structuredClone(args.slices);
          if (slices.some(s => s.readOnly ? s.check.length : !s.check.length))
            throw new Error("Specify a check only for each write slice");
          const plan = await request("plan", {slices});
          const en = english();
          const cap = Math.min(args.parallel ?? 4, slices.length);
          const header = [plan.repository, plan.ref, plan.head, plan.version].join("\n");
          const detail = [header, en ? `${slices.length} conversations, up to ${cap} at once (subject to desktop slots)`
            : `${slices.length} 个独立对话，预计最多并发 ${cap} 个，受桌面空余名额限制`,
            ...slices.map((s,i) => `${i+1}. ${s.name} · ${s.readOnly ? (en ? "Read only" : "只读") : plan.branches[i]}\n${s.goal}\n${s.paths.join(", ")}\n${JSON.stringify(s.check)}`)].join("\n\n");
          turn.done = true;
          const answer = await ask(en ? "Confirm batch" : "确认批量切片", detail, signal, cap, slices.length);
          const limit = answer === true ? cap : typeof answer === "string" && /^(?:[1-9]|10)$/.test(answer) ? Number(answer) : 0;
          if (turn !== active || signal?.aborted || !Number.isInteger(limit) || limit < 1 || limit > slices.length)
            return {content:[{type:"text",text:"Cancelled. No workers started."}]};
          const send = (action, data) => request(action, {version:plan.version, ...data});
          await send("start");
          try {
            const text = await runPlan({id, pi, worker, ctx, signal, slices, plan, limit, send, ask, en, header});
            turn.result = text;
            return {content:[{type:"text",text}]};
          } finally {
            await send("end");
          }
        } finally { turn.busy = false; }
      }});
  }
  return {install, prompt, reply};
}

// The package still owns worker lifecycle and desktop admission. Limit the
// number of outstanding calls here without reserving global slots.
async function runPlan({id, pi, worker, ctx, signal, slices, plan, limit, send, ask, en, header}) {
  const rows = slices.map(s => ({name:s.name, status:"interrupted"}));
  function snapshot() {
    // An unfinished row is interrupted when read from disk. No replay path.
    const text = table(rows,en);
    pi.appendEntry("umeko-batch", {id:plan.version, toolCallId:id, text});
    return text;
  }

  async function run(index) {
    const slice = slices[index], row = rows[index];
    let created = false, settled = false;
    try {
      if (signal?.aborted) {
        row.status = "cancelled";
        row.branch = null;
        return;
      }
      const record = await worker(id, slice, signal, ctx, async () => {
        signal?.throwIfAborted();
        const {cwd} = await send("create", {index});
        created = true;
        row.branch = plan.branches[index];
        if (row.branch) snapshot();
        return cwd;
      });
      const cancelled = signal?.aborted || ["aborted","stopped"].includes(record?.status);
      const status = cancelled ? "cancelled"
        : record?.status === "completed" && !record.pendingQuestion ? "completed" : "failed";
      if (created) {
        settled = true;
        Object.assign(row, await send("finish", {index, status}));
      } else {
        row.status = cancelled ? "cancelled" : "failed";
        row.branch = null;
        settled = true;
        await send("cancel", {index});
      }
      if (record?.error || slice.readOnly) row.detail = (record?.error || record?.result || "").slice(0,1500);
    } catch (error) {
      row.status = signal?.aborted ? "cancelled" : "failed";
      row.detail = error.message;
      if (!settled) {
        try { await send(created ? "finish" : "cancel", {index, status:row.status}); }
        catch (failure) { row.detail += " · " + failure.message; }
      }
    } finally {
      snapshot();
    }
  }

  snapshot();
  let next = 0;
  await Promise.all(Array.from({length:limit}, async () => {
    while (next < slices.length) await run(next++);
  }));

  const pending = rows.filter(r => r.status === "passed");
  for (const row of pending) {
    if (signal?.aborted) break;
    const index = rows.indexOf(row);
    let result = await send("merge", {index});
    if (result.status === "paused") {
      const remaining = pending.filter(r => r.status === "passed");
      for (const r of remaining) r.status = "paused";
      row.detail = result.detail;
      snapshot();
      const detail = header + "\n→ " + (result.head || plan.ref) + "\n" + table(rows,en);
      if (await ask(en ? "Confirm changed target" : "确认变更后的目标", detail, signal) !== true || signal?.aborted) break;
      try {
        await send("reconfirm", {head:result.head || plan.head});
        result = await send("merge", {index});
      } catch (error) {
        row.detail = error.message;
        break;
      }
      if (result.status === "paused") break;
      for (const r of remaining) r.status = "passed";
      delete row.detail;
    }
    Object.assign(row,result);
    if (result.head) plan.head = result.head;
    snapshot();
  }

  const merged = rows.filter(r => r.status === "merged");
  if (merged.length && !signal?.aborted && await ask(en ? "Remove clean worktrees and keep branches?" : "移除干净的工作树并保留分支？",
      merged.map(r => r.branch).join("\n"), signal) === true) {
    for (const row of merged) {
      if (signal?.aborted) break;
      try { await send("remove", {index:rows.indexOf(row)}); }
      catch (error) { row.detail = error.message; }
    }
  }
  return snapshot();
}
