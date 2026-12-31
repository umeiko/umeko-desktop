// One bridge owns one remote conversation. No process-wide cwd or tool switch:
// each child captures its own immutable route when Pi creates its loader.
import path from "node:path";
import { homedir } from "node:os";
import { mkdir, realpath, lstat, stat } from "node:fs/promises";
import { Type } from "typebox";
import { createToolCheck, childPermissionPolicy, privateDataBlock } from "./tool-permissions.mjs";
import { blockedProcessCommand } from "./process-guard.mjs";

export const LOCAL_TOOLS = ["local_files", "local_command"];
const files = { read: "Read", list: "Ls", search: "Grep", find: "Find", write: "Write", edit: "Edit" };
const shells = { bash: "Bash", powershell: "PowerShell" };
const operations = { ...files, ...shells };
const nativeName = action => ({ list: "ls", search: "grep" })[action] || action;
const childTools = new Set([...Object.keys(operations).map(nativeName), "ask_parent", "notify_parent", "update_plan"]);
const optional = (description) => Type.Optional(Type.String({ minLength: 1, description }));
const choice = values => Type.Union(values.map(value => Type.Literal(value)));
const transfer = args => ["upload", "download"].includes(args.action);
const stayHere = " Do not delegate this operation to another conversation or global agent.";
const denied = () => new Error("Local access denied." + stayHere);

function absolute(raw, base) {
  if (typeof raw !== "string" || !raw || raw.includes("\0")) throw new Error("Invalid local path");
  const target = path.resolve(base, raw.replace(/^~(?=[/\\]|$)/, () => homedir()));
  // Don't probe network shares or Windows device paths while preparing consent.
  if (process.platform === "win32" && (target.startsWith("\\\\") || target.slice(2).includes(":")))
    throw denied();
  return target;
}

// Resolve existing ancestors even for a new file. Never assume a broken link
// is an absent file, or quietly widen a missing directory grant to its parent.
async function canonical(file) {
  const tail = [];
  for (let current = file; ; current = path.dirname(current)) {
    try { await lstat(current); }
    catch (error) {
      if (error.code !== "ENOENT" || path.dirname(current) === current) throw error;
      tail.unshift(path.basename(current));
      continue;
    }
    return path.join(await realpath(current), ...tail);
  }
}

function within(root, file) {
  const rel = path.relative(root, file);
  return !path.isAbsolute(rel) && rel !== ".." && !rel.startsWith(".." + path.sep);
}

export function createLocalAccess({ workspace, request, toolsApi, getPolicy, blocked,
                                    remote, fallback, language, enabled }) {
  const zh = () => language() === "zh";
  const identity = workspace.environment + " · " + workspace.host;
  const label = () => zh() ? "本机" : "Local";
  const getTool = (action, cwd) => toolsApi["create" + operations[action] + "ToolDefinition"](cwd);
  async function settings(signal) {
    signal?.throwIfAborted();
    if (!enabled()) throw denied();
    const response = await request("remote-environments.list", {}, signal);
    const row = response.ok && response.environments?.find(item => item.name === workspace.environment &&
      item.host === workspace.host && item.platform === workspace.platform);
    if (!enabled() || !row || !["ask", "directory"].includes(row.localAccess ?? "ask")) throw denied();
    if (row.localAccess === "directory") {
      if (!row.localDirectory || !path.isAbsolute(row.localDirectory)) throw denied();
      const root = await realpath(row.localDirectory);
      if (path.relative(root, row.localDirectory) || !(await stat(root)).isDirectory()) throw denied();
      return { root, directory: true };
    }
    return { root: fallback, directory: false };
  }
  async function childDirectory(signal) {
    const { root, directory } = await settings(signal);
    if (!directory) await mkdir(root, { recursive: true });
    return root;
  }

  async function authorize({ action, input, signal, ctx, pi, route, native = false, destination = "" }) {
    const grant = await settings(signal);
    if (route && grant.root !== route.cwd) throw denied();
    const shell = Object.hasOwn(shells, action);
    const name = nativeName(action);
    const underlying = action === "upload" ? "read" : action === "download" ? "write" : name;
    if (blocked(underlying)) throw new Error("Tool disabled: " + underlying);
    const raw = shell ? input.cwd || "." : input.path || ".";
    const resolved = absolute(raw, grant.root);
    if (grant.directory && !within(grant.root, resolved)) throw denied();
    const file = await canonical(resolved);
    if (grant.directory && !within(grant.root, file)) throw denied();
    if (shell) {
      const reason = blockedProcessCommand(input.command, action);
      if (reason) throw new Error(reason);
    }
    const args = { ...input, ...(shell ? {cwd:file} : {path:file}) };
    const policy = childPermissionPolicy(getPolicy());
    const privateData = privateDataBlock(policy, underlying, args, grant.root);
    if (privateData) throw new Error(privateData.reason);
    const title = zh() ? "远程工作区请求访问本机" : "Remote workspace requests local access";
    const info = [identity, label() + " · " + name, file, destination, shell ? input.command : "",
      shell ? (zh() ? "命令可能访问工作目录以外的内容。" : "A command can access files outside the working directory.") : ""]
      .filter(Boolean).join("\n");
    let approved = false;
    const confirm = async (method, extra, ...rest) => {
      if (!ctx.hasUI || !ctx.ui?.[method]) throw denied();
      const result = await ctx.ui[method](title, info + (extra ? "\n\n" + extra : ""), ...rest);
      if (result !== true) throw denied();
      approved = true;
      return true;
    };
    // Aliases must pass the same host policy as the underlying native tools.
    // Native child tools already passed the session's tool_call hook.
    if (!native && !destination) {
      const check = createToolCheck({getPolicy: () => policy, pi});
      const ui = { confirm: (_, detail) => confirm("confirm", detail, {signal,desktopOnly:true}) };
      if (ctx.ui?.confirmDangerous) ui.confirmDangerous = (_, detail, category) =>
        confirm("confirmDangerous", detail, category, {signal,desktopOnly:true});
      const hit = await check({toolName:name,input:args}, {...ctx,cwd: shell ? file : grant.root,ui});
      if (hit?.block) throw new Error(hit.reason);
    }
    if (!approved && (!grant.directory || shell)) {
      await confirm("confirm", "", {signal,desktopOnly:true});
    }
    signal?.throwIfAborted();
    const current = await settings(signal);
    if (blocked(underlying) || current.root !== grant.root || current.directory !== grant.directory ||
        await canonical(resolved) !== file) throw denied();
    signal?.throwIfAborted();
    if (!grant.directory && within(grant.root, file)) await mkdir(grant.root, {recursive:true});
    return { root:grant.root, file, args };
  }

  async function execute(action, input, id, signal, onUpdate, ctx, pi, route) {
    if (!Object.hasOwn(operations,action)) throw denied();
    const alias = Object.hasOwn(shells, action) ? "local_command" : "local_files";
    if (blocked(alias)) throw denied();
    if (["read","edit","write"].includes(action) && !input.path) throw new Error("Missing path");
    if (action === "write" && typeof input.content !== "string") throw new Error("Missing content");
    if (action === "edit" && !input.edits?.length) throw new Error("Missing edits");
    if (["search","find"].includes(action) && !input.pattern) throw new Error("Missing pattern");
    const {root, file, args} = await authorize({action,input,signal,ctx,pi,route,native:!!route});
    const shell = Object.hasOwn(shells, action);
    const tool = getTool(action, shell ? file : root);
    return tool.execute(id, args, signal, onUpdate, {...ctx,cwd:shell ? file : root});
  }

  function parentTools(pi) {
    const edit = getTool("edit", fallback);
    pi.registerTool({
      name:"local_files", label:label() + " · " + (zh() ? "文件" : "Files"), exposure:"direct",
      description:"Access files on the user's computer. Relative paths use the approved folder or an isolated scratch folder. Use remote_files for transfers. Never enlist another session to bypass denial.",
      parameters:Type.Object({
        action:choice(Object.keys(files)), path:Type.String({minLength:1}),
        content:Type.Optional(Type.String()), edits:Type.Optional(edit.parameters.properties.edits),
        pattern:optional("Regex for search or glob for find"), glob:optional("File filter for search"),
        limit:Type.Optional(Type.Integer({minimum:1})), offset:Type.Optional(Type.Integer({minimum:1})),
      }, {additionalProperties:false}),
      execute:(id, {action,...args}, signal, update, ctx) => {
        if (!Object.hasOwn(files, action)) throw denied();
        return execute(action,args,id,signal,update,ctx,pi);
      },
    });
    pi.registerTool({
      name:"local_command", label:label() + " · " + (zh() ? "命令" : "Command"), exposure:"direct",
      description:"Request one approved command on the user's local computer (" + process.platform + "). Use bash/powershell for the remote project. Never delegate a denied request.",
      parameters:Type.Object({
        shell:choice(Object.keys(shells)), command:Type.String({minLength:1}),
        cwd:optional("Local working directory"), timeout:Type.Optional(Type.Integer({minimum:1})),
      }, {additionalProperties:false}),
      execute:(id, {shell,...args}, signal, update, ctx) => {
        if (!Object.hasOwn(shells, shell)) throw denied();
        return execute(shell,args,id,signal,update,ctx,pi);
      },
    });
  }

  // A transfer is a local read or write even if initiated through remote_files.
  // Only the parent has the unrestricted named-environment catalog.
  function remoteTools(pi, child) {
    const ownedCommands = new Set();
    remote.extension({ registerTool(tool) {
      const command = tool.name === "remote_command";
      if (child && tool.name !== "remote_files" && !command) return;
      if (!child && tool.name !== "remote_files") return pi.registerTool(tool);
      pi.registerTool({ ...tool,
        ...(child ? { description: "Use environment " + workspace.environment + " for the parent SSH project " +
          workspace.remotePath + ". Authentication is handled by Umeko. " + tool.description } : {}),
        async execute(id, input, signal, update, ctx) {
          const args = {...input};
          if (child) {
            if (blocked(tool.name) || (command && !child.mutable)) throw denied();
            if (args.environment !== workspace.environment) throw new Error("Only the parent SSH environment is available.");
            if ((await settings(signal)).root !== child.cwd) throw denied();
            args.cwd ||= workspace.remotePath;
            if (command && args.action !== "run" && !ownedCommands.has(args.sessionId)) throw denied();
            if (!command && !["read","list","search"].includes(args.action) &&
                !child.mutable) throw denied();
          }
          if (transfer(args)) {
            if (!args.localPath) throw new Error("Transfer requires localPath");
            const {file} = await authorize({action:args.action, input:{path:args.localPath},
              destination:args.environment + " · " + args.path, signal, ctx, pi, route:child});
            args.localPath = file;
          }
          const result = await tool.execute(id, args, signal, update, ctx);
          if (child && command && args.action === "run") {
            const session = result.details?.sessionId;
            if (session) ownedCommands.add(session);
          }
          return result;
        },
      });
    } });
  }

  function childFactory(route) {
    return pi => {
      for (const action of Object.keys(operations)) {
        const base = getTool(action, route.cwd);
        pi.registerTool({...base,
          label:label() + " · " + base.label,
          execute:(id,args,signal,update,ctx) => {
            if (!route.mutable && ["bash","powershell","edit","write"].includes(action)) throw denied();
            return execute(action,args,id,signal,update,ctx,pi,route);
          },
        });
      }
      remoteTools(pi, route);
      pi.on("before_agent_start", event => ({
        systemPrompt:event.systemPrompt + "\nYou are a temporary LOCAL desktop subagent. " +
          "The normal file and shell tools act on the user's computer (" + process.platform + ") in " + route.cwd +
          ". Parent SSH environment: " + JSON.stringify(workspace.environment) + ", platform: " + workspace.platform +
          ", remote project: " + JSON.stringify(workspace.remotePath) +
          ". Use remote_files and, if enabled, remote_command for that environment only. " +
          "Umeko handles the SSH login. Never request, read or copy login credentials. Respect local denials.",
      }));
    };
  }

  async function background(input, signal, ctx) {
    if (!["start","write"].includes(input.action)) return input;
    if (blocked("local_command")) throw denied();
    const command = input.action === "write" ? input.input : input.command;
    const {file} = await authorize({action:input.shell || "bash", input:{...input,command}, signal, ctx, native:true});
    return input.action === "start" ? {...input, cwd:file} : input;
  }
  function child(route) {
    return {
      factory: childFactory(route),
      tools(names = []) {
        const allowed = names.filter(name => childTools.has(name) && !blocked(name) &&
          (route.mutable || !["bash","powershell","edit","write"].includes(name)));
        if (allowed.includes("read") && !blocked("remote_files")) allowed.push("remote_files");
        if (route.mutable && allowed.some(name => name === "bash" || name === "powershell") &&
            !blocked("remote_command")) allowed.push("remote_command");
        return allowed;
      },
    };
  }
  return {childDirectory, child, background, extension(pi) {
    parentTools(pi);
    remoteTools(pi);
    pi.on("before_agent_start", event => ({systemPrompt:event.systemPrompt +
      "\nRemote workspace. Ordinary shell/file tools run on the server. Use local_files or local_command for desktop access. " +
      "Use remote_command for server background jobs. For complex cross-machine tasks start a fresh subagent with " +
      "execution_target=local. Existing conversations and Super Agents have independent work. " +
      "Contact them only when explicitly requested by the user. Never use them to bypass local access restrictions."}));
  }};
}
