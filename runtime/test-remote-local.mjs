import test from "node:test";
import assert from "node:assert/strict";
import { mkdtemp, mkdir, readFile, realpath, rm, symlink, writeFile } from "node:fs/promises";
import { join } from "node:path";
import { tmpdir } from "node:os";
import { createEditToolDefinition } from "./edit-tool.mjs";
import { createLocalAccess } from "./remote-local.mjs";
import { createUmekoControl } from "./umeko-control.mjs";

const toolsApi = await import(new URL("./core/tools/index.js", import.meta.resolve("@earendil-works/pi-coding-agent")));
const workspace = { environment:"lab", host:"user@lab:2222", platform:"linux", remotePath:"/project" };

function load(extension) {
  const tools = new Map();
  extension({registerTool: tool => tools.set(tool.name, tool), on() {}, registerCommand() {},
    getAllTools: () => [...tools.values()]});
  return (name, args, ctx, signal) => Promise.resolve().then(() =>
    tools.get(name).execute("call", args, signal, undefined, ctx));
}

async function setup(t) {
  const dir = await realpath(await mkdtemp(join(tmpdir(), "umeko-local-")));
  t.after(() => rm(dir, {recursive:true,force:true}));
  const local = join(dir,"local");
  await mkdir(local);
  await writeFile(join(local,"file.txt"),"alpha");
  const row = {...workspace, name:"lab", localAccess:"directory",localDirectory:local};
  const approvals = [], dispatched = [], blocked = new Set();
  const ctx = {cwd:dir,hasUI:true,ui:{confirm:async (...args) => { approvals.push(args); return true; }}};
  const access = createLocalAccess({
    workspace, fallback:join(dir,"scratch"), toolsApi:{...toolsApi,createEditToolDefinition},
    request:async op => {
      assert.equal(op,"remote-environments.list");
      return {ok:true,environments:[row]};
    },
    getPolicy:()=>({mode:"auto"}), blocked:name=>blocked.has(name), language:()=>"en", enabled:()=>true,
    remote:{extension(pi) {
      for (const name of ["remote_command","remote_files","remote_network"])
        pi.registerTool({name,execute:async (_,args)=>{
          dispatched.push(args);
          return {details:{sessionId:"owned"}};
        }});
    }},
  });
  return {local,dir,row,access,approvals,dispatched,blocked,ctx,call:load(access.extension)};
}

test("local files use Pi edit semantics and reject traversal and junctions, including new paths", async t => {
  const {call,local,dir,ctx,approvals,blocked} = await setup(t);
  const file = args => call("local_files",args,ctx);
  await file({action:"edit",path:"file.txt",edits:[{oldText:"alpha",newText:"beta"}]});
  assert.equal(await readFile(join(local,"file.txt"),"utf8"), "beta");
  await file({action:"write",path:"sub/new.txt",content:"ok"});
  assert.match((await file({action:"read",path:"sub/new.txt"})).content[0].text,/ok/);
  await symlink(dir,join(local,"outside"),process.platform === "win32" ? "junction" : "dir");
  for (const path of ["../escape","outside/sub/escape",join(dir,"local-extra","file")])
    await assert.rejects(file({action:"write",path,content:"bad"}),/denied/);
  blocked.add("read");
  await assert.rejects(file({action:"read",path:"file.txt"}),/disabled/);
  assert.equal(approvals.length,0);
});

test("ask, headless, revocation and host replacement fail closed", async t => {
  const {call,local,ctx,row,approvals,access} = await setup(t);
  delete row.localAccess;
  const request = {action:"read",path:join(local,"file.txt")};
  await call("local_files",request,ctx);
  assert.equal(approvals.length,1);
  assert.equal(approvals[0][2].desktopOnly,true);
  await assert.rejects(call("local_files",request,{...ctx,hasUI:false}),/denied/);
  ctx.ui.confirm = async () => { row.localAccess = "deny"; return true; };
  await assert.rejects(call("local_files",request,ctx),/denied/);
  await assert.rejects(access.childDirectory(),/denied/);
  await assert.rejects(access.background({action:"start",command:"echo ok"},undefined,ctx),/denied/);
  row.localAccess = "directory";
  row.host = "other";
  await assert.rejects(access.childDirectory(),/denied/);
});

test("desktop commands and background input require desktop consent even with a folder grant", async t => {
  const {call,ctx,local,access,approvals} = await setup(t);
  const job = await access.background({action:"start",shell:"bash",command:"echo ok"},undefined,ctx);
  assert.equal(job.cwd,local);
  await access.background({action:"write",input:"answer\n"},undefined,ctx);
  assert.equal(approvals.length,2);
  ctx.ui.confirm = async (_,detail) => {
    assert.ok([workspace.host,local,"echo no"].every(s => detail.includes(s)));
    return false;
  };
  await assert.rejects(call("local_command",{shell:"bash",command:"echo no"},ctx),/denied/);
});

test("children inherit only the bound environment and their own command sessions", async t => {
  const {access,local,ctx,dispatched,row} = await setup(t);
  const child = access.child({cwd:local,mutable:true});
  const call = load(child.factory);
  const cmd = args => call("remote_command",{environment:"lab",...args},ctx);
  await assert.rejects(cmd({action:"run",environment:"other",command:"echo bad"}),/parent SSH/);
  await assert.rejects(cmd({action:"kill",sessionId:"foreign"}),/denied/);
  await cmd({action:"run",command:"echo ok"});
  await cmd({action:"read",sessionId:"owned"});
  assert.equal(dispatched[0].cwd,workspace.remotePath);
  const args = {environment:"lab",action:"upload",localPath:"../outside",path:"file.txt"};
  await assert.rejects(call("remote_files",args,ctx),/denied/);
  await call("remote_files",{...args,localPath:"file.txt"},ctx);
  assert.equal(dispatched.at(-1).localPath,join(local,"file.txt"));
  const readonly = access.child({cwd:local,mutable:false});
  assert.deepEqual(readonly.tools(["read","bash","edit","submit_to_chatbox","mcp__test","umeko_desktop"]),["read","remote_files"]);
  await assert.rejects(load(readonly.factory)("remote_files",{...args,action:"write"},ctx),/denied/);
  row.localAccess = "ask";
  await assert.rejects(call("read",{path:"file.txt"},ctx),/denied/);
  await assert.rejects(cmd({action:"read",sessionId:"owned"}),/denied/);
  assert.equal(dispatched.length,3);
});

test("remote sessions cannot silently redirect work to a busy chat via either tool or a batch", async () => {
  const controller = createUmekoControl({emit:()=>assert.fail("request sent without consent")});
  const call = load(pi=>controller.extension(pi,{remoteWorkspace:workspace}));
  const ctx = {hasUI:true,ui:{confirm:async (_,detail,opts) => {
    assert.ok(opts.desktopOnly && detail.includes("busy") && detail.includes("task"));
    return false;
  }}};
  const send = {operation:"sessions.send",arguments:{id:"busy",text:"task"}};
  for (const [name,args] of [["super_agent",{action:"chat",targetId:"busy",text:"task"}],
    ["umeko_desktop",send],["umeko_desktop",{operation:"batch",arguments:{operations:[send]}}]]) {
    const result = await call(name,args,ctx);
    assert.equal(result.isError,true);
    assert.match(result.content[0].text,/Contact denied/);
  }
});
