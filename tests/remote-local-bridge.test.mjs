import test from "node:test";
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { createServer } from "node:http";
import { once } from "node:events";
import { createInterface } from "node:readline";
import { mkdtempSync, mkdirSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const root = fileURLToPath(new URL("../", import.meta.url));
const release = join(root, "runtime/releases/coding-1.5.2");

// Only replace the SSH connection. Exercise the actual bridge, loader, child
// admission, permissions, SSH file tool and the desktop tool definitions.
const fixture = String.raw`
  import { RemoteConnection } from "$TRANSPORT";
  import { nativePathFromUri, remotePathToUri } from "$PATHS";
  const content = Buffer.from("server-copy");
  Object.assign(RemoteConnection.prototype, {
    async ready() {
      const home = remotePathToUri("/work", "linux");
      return {cwd:home, userHomeDir:home, platformOs:"linux"};
    },
    async waitForReady() { return this.ready(); },
    async rpc(method, params = {}) {
      const path = params.path && nativePathFromUri(params.path, "linux");
      if (method === "fs/canonicalize") return {path:params.path};
      if (method === "fs/getMetadata" && ["/work", "/work/item.txt"].includes(path))
        return {isFile:path.endsWith(".txt"), isDirectory:path === "/work", isSymlink:false, size:content.length};
      if (method === "fs/readFile" && path === "/work/item.txt") return {dataBase64:content.toString("base64")};
      if ((method === "fs/open" && path === "/work/item.txt") || method === "fs/close") return {};
      if (method === "fs/readBlock") return {chunk:content.subarray(params.offset, params.offset + params.len).toString("base64")};
      throw new Error("ENOENT: no such file or directory: " + path);
    },
  });
`.replace("$TRANSPORT", pathToFileURL(join(release, "remote-transport.mjs")).href)
  .replace("$PATHS", pathToFileURL(join(release, "remote-paths.mjs")).href);

test("remote workspace can run independent local and server children without redirecting another chat", async t => {
  for (const file of ["bridge.mjs","remote-local.mjs"])
    assert.deepEqual(readFileSync(join(release,file)), readFileSync(join(root,"runtime",file)), "Run prepare_runtime.py first");
  const dir = mkdtempSync(join(tmpdir(), "umeko-dual-"));
  const local = join(dir, "local"), mirror = join(dir,"mirror");
  for (const cwd of [local, mirror]) mkdirSync(cwd);
  writeFileSync(join(local, "item.txt"), "desktop-copy");
  writeFileSync(join(mirror, "item.txt"), "wrong-mirror");
  const seen = {}, requests = [], dialogs = [], events = [];
  const server = createServer(async (req,res) => {
    let raw = ""; for await (const chunk of req) raw += chunk;
    const {messages,tools} = JSON.parse(raw);
    const system = messages.filter(m => ["system","developer"].includes(m.role)).map(m => m.content).join("\n");
    const who = system.includes("temporary LOCAL") ? "local" : system.includes("notify_parent") ? "remote" : "parent";
    const turn = (seen[who] ||= []).push({system,tools,messages});
    const calls = [];
    function call(name, args) {
      const index = calls.length;
      calls.push({index,id:who + turn + "-" + index,type:"function",function:{name,arguments:JSON.stringify(args)}});
    }
    if (who === "parent" && turn === 1) {
      for (const execution_target of ["local","remote"]) call("subagent", {
        subagent_type:"general-purpose", description:execution_target + " task", prompt:"inspect file", execution_target,
        run_in_background:false,
      });
    } else if (who === "parent" && turn === 2) {
      call("local_files", {action:"read", path:"item.txt"});
      call("read", {path:"item.txt"});
      call("local_command", {shell:"bash",command:"echo parent-desktop"});
    } else if (who === "parent" && (turn === 4 || turn === 5)) {
      call("subagent",{resume:events.find(e=>e.subagent?.executionTarget === "local").subagent.id,
        subagent_type:"general-purpose", description:"resume local", prompt:"compare files again",
        ...(turn === 4 ? {execution_target:"remote"} : {}), run_in_background:false});
    } else if (who !== "parent" && (turn === 1 || (who === "local" && turn === 3))) {
      call("read", {path:"item.txt"});
      if (who === "local") {
        call("remote_files",{action:"read",environment:"lab",path:"item.txt"});
        call("bash",{command:"echo child-desktop"});
      }
    }
    const chunk = (delta, finish = null) => "data: " + JSON.stringify({
      id:"fixture", object:"chat.completion.chunk",created:1,model:"test-model",
      choices:[{index:0,delta,finish_reason:finish}],
    }) + "\n\n";
    res.writeHead(200, {"Content-Type":"text/event-stream"});
    res.end(chunk({role:"assistant"}) + chunk(calls.length ? {tool_calls:calls} : {content:who + " done"}) +
      chunk({},calls.length ? "tool_calls" : "stop") + "data: [DONE]\n\n");
  });
  server.listen(0, "127.0.0.1"); await once(server, "listening");
  let stderr = "";
  t.after(async () => {
    server.closeAllConnections(); await new Promise(resolve => server.close(resolve));
    rmSync(dir,{recursive:true,force:true});
  });
  async function run(sessionFile) {
    const bridge = spawn(process.execPath, ["--import","data:text/javascript," + encodeURIComponent(fixture),
      join(release,"bridge.mjs")], {cwd:dir,windowsHide:true});
    const send = item => bridge.stdin.write(JSON.stringify(item) + "\n");
    const lines = createInterface({input:bridge.stdout});
    bridge.stderr.on("data", chunk => { stderr = (stderr + chunk).slice(-2000); });
    const timer = setTimeout(() => bridge.kill(), 30000);
    try {
      const workspace = {environment:"lab",host:"lab.invalid",platform:"linux",remotePath:"/work"};
      send({type:"prompt",sessionFile,text:"inspect local and remote copies", gateway:"http://127.0.0.1:" + server.address().port + "/",
        token:"fixture",workspace:mirror,defaultCwd:mirror,dataDir:dir,agentDir:join(dir,"agent"),sessionDir:join(dir,"sessions"),
        model:"test-model",models:[{id:"test-model",contextWindow:128000}],agent:{safeMode:false},
        remoteWorkspaceEnabled:true,remoteWorkspace:workspace});
      for await (const line of lines) {
        const event = JSON.parse(line);
        events.push(event);
        if (event.type === "umeko_request") {
          requests.push(event.operation);
          send({type:"umeko_response",id:event.id,result:{ok:true,environments:[{
            ...workspace,name:"lab",localAccess:"directory",localDirectory:local,
          }]}});
        } else if (event.type === "ui_request") {
          dialogs.push(event);
          send({type:"ui_response",id:event.id,value:true});
        } else if (event.type === "done" && event.action === "prompt") break;
      }
    } finally {
      clearTimeout(timer);
      if (bridge.exitCode === null && !bridge.signalCode) {
        bridge.kill();
        await once(bridge,"exit");
      }
    }
  }
  await run();
  const output = who => (seen[who]?.at(-1)?.messages || []).filter(m=>m.role==="tool").map(m=>m.content).join("\n");
  const diagnostic = [stderr,output("parent"),events.filter(e=>e.type==="error").map(e=>e.message)].join("\n");
  assert.ok(seen.parent?.[0].tools.find(t=>t.function.name==="subagent")?.function.parameters.properties.execution_target,diagnostic);
  assert.match(output("parent"),/local done/,diagnostic);
  assert.match(output("parent"),/remote done/);
  for (const who of ["local","parent"]) {
    assert.match(output(who),/desktop-copy/);
    assert.match(output(who),/server-copy/);
    assert.doesNotMatch(output(who),/wrong-mirror/);
  }
  assert.match(output("remote"),/server-copy/);
  assert.match(output("local"), /child-desktop/);
  assert.match(output("parent"), /parent-desktop/);
  for (const command of ["echo parent-desktop", "echo child-desktop"])
    assert.ok(dialogs.some(d => d.desktopOnly && d.detail.includes(command) &&
      d.detail.includes("lab.invalid") && d.detail.includes(local)));
  for (const target of ["remote","local"])
    assert.ok(events.some(e => e.subagent?.executionTarget === target && e.subagent?.result === target + " done"));
  assert.doesNotMatch(output("remote"),/desktop-copy|wrong-mirror/);
  const sessions = join(dir,"sessions");
  const parent = readdirSync(sessions).find(name=>name.endsWith(".jsonl") &&
    readFileSync(join(sessions,name),"utf8").includes("umeko-subagent-context"));
  assert.ok(parent);
  await run(join(sessions,parent));
  assert.match(output("parent"),/Resume keeps its original workspace/);
  assert.match(output("parent"),/local done/);
  assert.equal(seen.local.length,4,stderr);
  const resumed = seen.local.at(-1).messages.filter(m=>m.role==="tool").slice(-3);
  assert.match(JSON.stringify(resumed),/desktop-copy/);
  assert.match(JSON.stringify(resumed),/server-copy/);
  assert.ok(!requests.includes("sessions.send") && !requests.includes("super_agent"));
  assert.ok(!seen.local[0].tools.some(t=>["super_agent","umeko_desktop","remote_network"].includes(t.function.name)));
});
