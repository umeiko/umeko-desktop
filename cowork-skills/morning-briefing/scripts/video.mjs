// Desktop owns the worker. Each connection only submits a command or reads its status.
import {createConnection} from "node:net";
import {tmpdir} from "node:os";
import {join} from "node:path";
import {setTimeout as delay} from "node:timers/promises";
import {parseArgs} from "node:util";

const session = process.env.UMEKO_BRIEFING_SESSION;
const name = "umeko-video-" + session;
const path = process.platform === "win32" ? "\\\\.\\pipe\\" + name : join(tmpdir(), name);

function send(command) {
  return new Promise((resolve, reject) => {
    const socket = createConnection(path);
    let line = "";
    socket.setEncoding("utf8");
    socket.setTimeout(15000, () => socket.destroy());
    socket.on("connect", () => socket.write(JSON.stringify(command) + "\n"));
    socket.on("data", chunk => {
      line += chunk;
      if (!line.includes("\n")) return;
      socket.destroy();
      try { resolve(JSON.parse(line)); } catch (error) { reject(error); }
    });
    const disconnected = () => reject(new Error("Video service unavailable. Use the main Morning Briefing session; check status before retrying."));
    socket.on("error", disconnected);
    socket.on("close", disconnected);
  });
}

async function main() {
  const {positionals: [action, id, ...rest], values} = parseArgs({allowPositionals:true, options:{
    voice:{type:"string"}, language:{type:"string"}, length:{type:"string"}, from:{type:"string"},
    "no-wait":{type:"boolean"}
  }});
  const usage = "Usage: node video.mjs create [--voice ID] [--language zh|en|ja] [--length brief|standard|detailed] [--from OLD_ID] | status [ID] | prepare|render|resume|cancel ID [--no-wait]";
  const valid = value => /^[a-f0-9]{32}$/.test(value ?? "");
  if (rest.length || !["create","prepare","render","resume","status","cancel"].includes(action) ||
      (action === "create" ? id !== undefined || (values.from && !valid(values.from)) :
        (action !== "status" || id !== undefined) && !valid(id)) ||
      (action !== "create" && ["voice","language","length","from"].some(key => values[key] !== undefined))) throw new Error(usage);
  if (!/^[a-f0-9]{24}$/.test(session ?? "")) throw new Error("Use the main Morning Briefing session's shell.");
  const command = {action, id:id ?? values.from, voice:values.voice, language:values.language, length:values.length};
  if (Buffer.byteLength(JSON.stringify(command)) >= 4096) throw new Error(usage);
  let result = await send(command);
  if (!values["no-wait"] && ["prepare","render","resume"].includes(action)) {
    let phase, interval = 200;
    while (["preparing","rendering"].includes(result.status)) {
      if (phase !== result.phase) {
        phase = result.phase;
        console.log(JSON.stringify({requestId:result.requestId,phase}));
      }
      await delay(interval);
      interval = Math.min(2000, interval * 2);
      result = await send({action:"status", id:result.requestId});
    }
  }
  console.log(JSON.stringify(result));
  if (result.status === "failed" || (["cancelled","interrupted","stopping"].includes(result.status) &&
      action !== "cancel" && action !== "status")) process.exitCode = 1;
}

main().catch(error => {
  console.error(error.message);
  process.exitCode = 1;
});
