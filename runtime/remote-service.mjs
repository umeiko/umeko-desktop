// Desktop-level persistent remote environment service (JSONL over stdio).
// Serves the WorkspacePicker dialog, Settings add/test actions, and the plugin
// WorkspaceExecutor even when no Pi bridge session is active.
import { createInterface } from "node:readline";
import { createRemoteEnvironments } from "./remote-environments.mjs";
import { connectionFs, readRemoteProjectResources } from "./remote-project-resources.mjs";

const emit = payload => process.stdout.write(JSON.stringify(payload) + "\n");

let configuredEnvironments = [];
let serviceConfig = {};
const inflight = new Map();
const leaseReplies = new Map();
let leaseSequence = 0;

const remote = createRemoteEnvironments({
  request: async (operation, args) => {
    if (operation === "localCapabilities.acquireRuntimeLease" || operation === "localCapabilities.releaseRuntimeLease") {
      const id = ++leaseSequence;
      return new Promise(resolve => {
        leaseReplies.set(id, resolve);
        emit({ type: "runtimeLease", id, operation, args });
      });
    }
    if (operation === "remote-environments.list") {
      return { ok: true, environments: configuredEnvironments };
    }
    return { ok: false, error: `Unsupported operation: ${operation}` };
  },
  emit: event => emit(event),
  getConfig: () => serviceConfig,
  getNetworkConfig: () => serviceConfig.remoteNetwork,
});

function updateEnvironments(list) {
  if (Array.isArray(list)) {
    configuredEnvironments = list.filter(row => row && typeof row.name === "string" && typeof row.host === "string" && typeof row.platform === "string");
  }
}

async function handle(message) {
  if (!message || typeof message !== "object") return;
  if (message.type === "remote_ssh_password_reply") {
    remote.passwordReply(message);
    return;
  }
  if (message.type === "runtimeLeaseReply") {
    leaseReplies.get(message.id)?.(message.result);
    leaseReplies.delete(message.id);
    return;
  }
  if (message.type === "cancel" && message.id) {
    inflight.get(message.id)?.abort();
    return;
  }
  const { id, method, params = {} } = message;
  if (Array.isArray(params.environments)) updateEnvironments(params.environments);
  if (params.remoteTestSshCommand !== undefined) {
    serviceConfig = { ...serviceConfig, remoteTestSshCommand: params.remoteTestSshCommand };
  }
  if (params.remoteExecAssets && typeof params.remoteExecAssets === "object") {
    serviceConfig = { ...serviceConfig, remoteExecAssets: params.remoteExecAssets };
  }
  if (typeof params.localCapabilitiesRoot === "string") {
    serviceConfig = { ...serviceConfig, localCapabilitiesRoot: params.localCapabilitiesRoot };
  }
  if (params.remoteNetwork && typeof params.remoteNetwork === "object") {
    const { enabled, proxy } = params.remoteNetwork;
    const previous = serviceConfig.remoteNetwork;
    if (!previous || previous.enabled !== enabled || previous.proxy !== proxy) {
      serviceConfig.remoteNetwork = { enabled, proxy };
      remote.refreshNetwork();
    }
  }

  const controller = new AbortController();
  if (id !== undefined) inflight.set(id, controller);

  try {
    let result;
    if (method === "setConfig") {
      updateEnvironments(params.environments);
      if (params.remoteTestSshCommand !== undefined) {
        serviceConfig = { ...serviceConfig, remoteTestSshCommand: params.remoteTestSshCommand };
      }
      result = { ok: true };
    } else if (method === "sshHosts") {
      result = remote.sshHosts(params.file ? { file: params.file } : {});
    } else if (method === "detectPlatform") {
      result = await remote.detectPlatform(params.host, {
        acceptNewHostKey: params.acceptNewHostKey === true,
        identityFile: typeof params.identityFile === "string" ? params.identityFile : "",
        auth: params.auth && typeof params.auth === "object" ? params.auth : null,
        keyStoreDir: typeof params.keyStoreDir === "string" ? params.keyStoreDir : "",
        signal: controller.signal,
      });
    } else if (method === "test") {
      result = await remote.test({ name: params.name }, controller.signal);
    } else if (method === "home") {
      result = await remote.home({ name: params.name }, controller.signal);
    } else if (method === "browse") {
      result = await remote.browse({ name: params.name, path: params.path, includeFiles: params.includeFiles === true }, controller.signal);
    } else if (method === "mkdir") {
      result = await remote.mkdir({ name: params.name, path: params.path }, controller.signal);
    } else if (method === "workspaceOp") {
      result = await remote.workspaceOp(params, controller.signal);
    } else if (method === "projectResources") {
      // Project instruction files, Skills, prompt templates, settings and MCP
      // configuration of a remote project, read from the server.
      if (typeof params.name !== "string" || !params.name || typeof params.remotePath !== "string" || !params.remotePath) {
        result = { ok: false, error: "Provide name and remotePath." };
      } else {
        const entry = await remote.getEntry(params.name, controller.signal);
        await entry.connection.waitForReady(controller.signal);
        const platform = entry.platform || params.platform || "linux";
        result = { ok: true, ...await readRemoteProjectResources({
          fs: connectionFs(entry, platform, controller.signal), remotePath: params.remotePath, platform }) };
      }
    } else if (method === "close") {
      remote.close(params.name);
      result = { ok: true };
    } else if (method === "shutdown") {
      remote.dispose();
      if (id !== undefined) emit({ type: "response", id, result: { ok: true } });
      process.exit(0);
    } else {
      result = { ok: false, error: `Unknown method: ${method}` };
    }
    if (id !== undefined) emit({ type: "response", id, result });
  } catch (error) {
    if (id !== undefined) {
      emit({ type: "response", id, result: { ok: false, error: error?.message || String(error), aborted: error?.name === "AbortError" } });
    }
  } finally {
    if (id !== undefined) inflight.delete(id);
  }
}

const rl = createInterface({ input: process.stdin });
rl.on("line", line => {
  if (!line.trim()) return;
  try {
    void handle(JSON.parse(line));
  } catch (error) {
    emit({ type: "error", message: error.message });
  }
});
rl.on("close", () => {
  for (const controller of inflight.values()) controller.abort();
  inflight.clear();
  remote.dispose();
});

emit({ type: "ready" });
