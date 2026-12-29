import {
  type AcpSender,
  type AgentDiscoveryContext,
  createHostProcesses,
  defineAgent,
  type HostChildProcess,
  type JsonValue,
  spawnAgentProcess,
} from "@ora-space/plugin-sdk";

const encoder = new TextEncoder();
let child: HostChildProcess | undefined;

async function* lines(stream: ReadableStream<Uint8Array>) {
  const reader = stream.getReader();
  const decoder = new TextDecoder();
  let pending = "";
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      const parts = (pending + decoder.decode(value, { stream: true })).split(
        "\n",
      );
      pending = parts.pop()!;
      for (const part of parts) yield part.trim();
    }
    const tail = (pending + decoder.decode()).trim();
    if (tail) yield tail;
  } finally {
    reader.releaseLock();
  }
}

async function relay(process: HostChildProcess, send: AcpSender) {
  for await (const line of lines(process.stdout)) {
    if (!line || child !== process) continue;
    const frame = JSON.parse(line) as JsonValue;
    if (frame && typeof frame === "object" && !Array.isArray(frame)) {
      await send(frame);
    }
  }
}

async function drainDiagnostics(process: HostChildProcess) {
  for await (const line of lines(process.stderr)) {
    // Show recognizable launch errors without logging conversation or provider data.
    if (line.includes("unrecognized arguments: --connect-only")) {
      plugin.logger.error(
        "Update Umeko-cli.exe to a build that supports acp --connect-only.",
      );
    }
  }
}

async function supervise(process: HostChildProcess, send: AcpSender) {
  try {
    await Promise.all([
      relay(process, send),
      drainDiagnostics(process),
      process.exited,
    ]);
  } catch {
    plugin.logger.error("The Umeko ACP stream failed.");
  }
  // Closing the plugin connection tells Ora immediately that the ACP peer is gone.
  if (child === process) Deno.exit(1);
}

async function readModelAliases(process: HostChildProcess): Promise<string[]> {
  const [output, diagnostics, exit] = await Promise.all([
    new Response(process.stdout).text(),
    new Response(process.stderr).text(),
    process.exited,
  ]);
  if (exit.code !== 0) {
    if (diagnostics.includes("Open Umeko Desktop")) {
      throw new Error("Open Umeko Desktop with the same profile and retry.");
    }
    throw new Error(
      "Could not list models. Check that Umeko-cli.exe supports the models command.",
    );
  }
  const aliases: unknown = JSON.parse(output);
  if (
    !Array.isArray(aliases) ||
    !aliases.every((alias) => typeof alias === "string" && alias.trim())
  ) {
    throw new Error("Umeko-cli.exe returned an invalid model list.");
  }
  return [...new Set<string>(aliases)];
}

async function discover({ cwd, deadline }: AgentDiscoveryContext) {
  const remaining = deadline - Date.now() - 250;
  if (remaining <= 0) throw new Error("Umeko model discovery timed out.");
  const probe = spawnAgentProcess(
    processes,
    { command: "Umeko-cli.exe" },
    { args: ["models"], cwd },
  );
  let timer: number | undefined;
  const timeout = new Promise<never>((_, reject) => {
    timer = setTimeout(
      () => reject(new Error("Umeko model discovery timed out.")),
      Math.min(remaining, 5_000),
    );
  });
  try {
    const aliases = await Promise.race([probe.then(readModelAliases), timeout]);
    return { models: aliases.map((id) => ({ id, displayName: id })) };
  } catch (error) {
    // If spawn answers after the deadline, reclaim that process too.
    void probe.then((process) => process.kill()).catch(() => {});
    throw error;
  } finally {
    clearTimeout(timer);
  }
}

const plugin = defineAgent({
  async start({ cwd }, send) {
    // Ora's host spawns the Windows console executable directly from the user's PATH.
    const process = await spawnAgentProcess(
      processes,
      { command: "Umeko-cli.exe" },
      { args: ["acp", "--connect-only"], cwd },
    );
    child = process;
    void supervise(process, send);
  },
  async stop() {
    const process = child;
    child = undefined;
    if (process) {
      await process.closeStdin();
      await process.exited;
    }
  },
  discover,
  async onAcp(frame) {
    if (child) await child.write(encoder.encode(JSON.stringify(frame) + "\n"));
  },
});

const processes = createHostProcesses(plugin);
await plugin.run();
