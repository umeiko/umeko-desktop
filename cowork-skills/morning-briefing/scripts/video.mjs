// Only the current desktop video request supplies the voice, paths and credentials.
import {createConnection} from "node:net";
import {tmpdir} from "node:os";
import {join} from "node:path";
import {createInterface} from "node:readline";

const [command, request] = process.argv.slice(2);
const session = process.env.UMEKO_BRIEFING_SESSION;
if (!["prepare", "render"].includes(command) || !/^[a-f0-9]{32}$/.test(request ?? "")) {
  console.error("Usage: node video.mjs prepare|render <request id from this edition>");
  process.exit(2);
}
if (!/^[a-f0-9]{24}$/.test(session ?? "")) {
  console.error("Use the main Morning Briefing session's shell for this video request.");
  process.exit(2);
}

const name = "umeko-video-" + session + "-" + request;
const path = process.platform === "win32" ? "\\\\.\\pipe\\" + name : join(tmpdir(), name);
const socket = createConnection(path);
const lines = createInterface({input: socket});
let finished = false;
process.exitCode = 1;
socket.on("connect", () => socket.write(command + "\n"));
lines.on("error", () => {
  if (!finished) console.error("Video request unavailable. Check the current session and edition ID.");
});
lines.on("line", line => {
  const result = JSON.parse(line);
  console.log(line);
  if (result.status) {
    finished = true;
    if (["ready", "completed"].includes(result.status)) process.exitCode = 0;
    socket.destroy();
  }
});
socket.on("close", error => {
  if (!finished && !error) console.error("Video request interrupted before completion.");
});
