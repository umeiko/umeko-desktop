// Only the community package loader resolves this facade. Keep its native
// session lifecycle and retry implementation, with Umeko's in-memory policy.
export * from "./node_modules/@earendil-works/pi-coding-agent/dist/index.js";
import { SettingsManager as NativeSettingsManager, resizeImage } from "./node_modules/@earendil-works/pi-coding-agent/dist/index.js";
import { codeIntelExtension } from "./code-intel.mjs";
import { createAgentSession as nativeCreateAgentSession } from "./node_modules/@earendil-works/pi-coding-agent/dist/index.js";
import { DefaultResourceLoader as NativeResourceLoader } from "./node_modules/@earendil-works/pi-coding-agent/dist/index.js";
import { GATEWAY_HTTP_IDLE_TIMEOUT_MS, NETWORK_RETRY } from "./network-retry.mjs";
import { SUBAGENT_COMPLETION_HINT } from "./resources.mjs";
import { backgroundJobsExtension } from "./background-jobs.mjs";
import { createToolPermissionExtension, childPermissionPolicy, childPermissionUI } from "./tool-permissions.mjs";
import { createRecentImagesExtension } from "./recent-images.mjs";
import { editToolExtension } from "./edit-tool.mjs";
import { coworkSubagentFromPrompt, coworkSubagentResources, coworkSubagentTools } from "./cowork-subagents.mjs";
import { CHATBOX_TOOL, chatboxExtension } from "./chatbox.mjs";
import { ANALYZE_IMAGE } from "./auxiliary-vision.mjs";
import { localGlobalContextFile, remoteProjectFor, remoteResourceLoaderOptions } from "./remote-project-resources.mjs";

const permissionHost = () => globalThis[Symbol.for("umeko:tool-permission-host")];
const remoteWorkspaceFactory = () => globalThis[Symbol.for("umeko:remote-workspace-factory")];

export class DefaultResourceLoader extends NativeResourceLoader {
  constructor(options = {}) {
    const profile = coworkSubagentFromPrompt(options.systemPromptOverride);
    const scoped = profile ? coworkSubagentResources(profile) : {};
    // A child of a remote session works in the same mirror folder: use the
    // server project's files, and never treat the mirror as a local project.
    const local = !profile && permissionHost()?.localChild?.();
    if (local) {
      options.settingsManager?.setProjectTrusted?.(false);
      options = {...options,noExtensions:true,noContextFiles:true,noSkills:true};
    }
    const remote = profile || local ? undefined : remoteProjectFor(options.cwd);
    if (remote) {
      options.settingsManager?.setProjectTrusted?.(false);
      options = { ...options, ...remoteResourceLoaderOptions(remote,
        { globalContextFile: localGlobalContextFile(options.agentDir), base: options }) };
    }
    // Archive handles are scoped to the parent SessionManager. A child must
    // never inherit the parent's extension or gain a path to its spills.
    const factories = (scoped.extensionFactories || options.extensionFactories || [])
      .filter(item => item?.name !== "umeko-session-archive" && item?.name !== "umeko-plan");
    super({ ...options, ...scoped, extensionFactories: [
      ...factories,
      ...(!remote && !local && !factories.some(item => item.name === "code-intel" || item.name === "remote-workspace")
        ? [codeIntelExtension(permissionHost()?.getPolicy?.()?.dataDir)] : []),
      ...(globalThis[Symbol.for("umeko:tool-visibility-host")]?.childPlanExtensions?.(profile) || []),
      ...((profile || !remoteWorkspaceFactory()) &&
          !factories.some(item => item.name === "remote-workspace" || item.name === "umeko-edit") ?
        [{ name: "umeko-edit", hidden: true, replaceable: false,
          factory: globalThis[Symbol.for("umeko:tool-visibility-host")]?.editFactory?.(options.cwd) || editToolExtension }] : []),
      ...[globalThis[Symbol.for("umeko:compaction")]?.extension].filter(Boolean),
      ...(profile || factories.some(item => item.name === "chatbox") ? [] : [{name: "chatbox", builtin: true, replaceable: false,
        factory: pi => chatboxExtension(pi, globalThis[Symbol.for("umeko:chatbox-preferences")])}]),
      ...(globalThis[Symbol.for("umeko:gateway-recovery")] ? [{name: "gateway-continuation", hidden: true, replaceable: false,
        factory: globalThis[Symbol.for("umeko:gateway-recovery")].extension}] : []),
      { name: "recent-images", hidden: true, replaceable: false,
        factory: createRecentImagesExtension({ getLimit: () => globalThis[Symbol.for("umeko:recent-images-policy")]?.getLimit(), resizeImage }) },
      { name: "auxiliary-vision", hidden: true, replaceable: false,
        factory: pi => globalThis[Symbol.for("umeko:auxiliary-vision")]?.contextExtension(pi) },
      ...(!profile || coworkSubagentTools(profile).includes(ANALYZE_IMAGE) ? [{
        name: "vision-routing", hidden: true, replaceable: false,
        factory: pi => globalThis[Symbol.for("umeko:auxiliary-vision")]?.promptExtension(pi, {
          isEnabled: () => globalThis[Symbol.for("umeko:vision-routing-enabled")]?.() !== false,
        }),
      }] : []),
      ...(factories.some(item => item.name === "umeko-control") ? [] : [{name:"umeko-control", builtin:true, replaceable:false,
        factory: pi => globalThis[Symbol.for("umeko:auxiliary-vision")]?.toolExtension(pi)}]),
      ...(factories.some(item => item.name === "background-jobs") ? [] :
        [{ name: "background-jobs", builtin: true, replaceable: false, factory: globalThis[Symbol.for("umeko:background-jobs-factory")] || backgroundJobsExtension }]),
      { name: "tool-permissions", hidden: true, replaceable: false,
        factory: createToolPermissionExtension({ getPolicy: () => childPermissionPolicy(permissionHost()?.getPolicy()) }) },
      ...(!remote && !local && permissionHost()?.hooks ? [permissionHost().hooks()] : []),
      // In a remote project session the bridge publishes its server tool factory:
      // read/write/edit/bash/ls/find/grep then run on the server, not on the local mirror.
      ...(!profile && remoteWorkspaceFactory() && !factories.some(item => item.name === "remote-workspace") ?
        [{ name: "remote-workspace", hidden: true, replaceable: false, factory: local?.factory || remoteWorkspaceFactory()() }] : []),
    ], ...(globalThis[Symbol.for("umeko:skill-policy-host")]?.enabled() === false ? {
      noSkills: true, skillsOverride: result => ({ ...result, skills: [] }),
    } : {}) });
    this.coworkProfile = profile;
    this.localChild = local;
  }
  getAppendSystemPrompt() {
    const append = super.getAppendSystemPrompt();
    return this.getSystemPrompt()?.includes(SUBAGENT_COMPLETION_HINT) || append.some(text=>text.includes(SUBAGENT_COMPLETION_HINT))
      ? append : [...append, SUBAGENT_COMPLETION_HINT];
  }
}

// Observe public native session events without patching the community package.
// Jiti and ESM can load separate module instances; the process-local symbol is
// the narrow handoff between its SDK facade and the desktop extension.
export async function createAgentSession(options) {
  const profile = options?.resourceLoader?.coworkProfile;
  const visibility = globalThis[Symbol.for("umeko:tool-visibility-host")];
  const retries = globalThis[Symbol.for("umeko:stream-retry-policy")]?.getMaxRetries?.(options?.model?.id);
  const settings = options?.settingsManager;
  if (settings && typeof retries === "number") {
    settings.applyOverrides({retry: {...settings.getSettings().retry, maxRetries: retries}});
  }
  const canDeliver = !profile && visibility?.canDeliverChatbox?.();
  const local = options?.resourceLoader?.localChild;
  const tools = local ? local.tools(options.tools) :
    canDeliver && Array.isArray(options.tools) ? [...new Set([...options.tools, CHATBOX_TOOL])] : options.tools;
  const result = await nativeCreateAgentSession({...options, tools, excludeTools: ["session_archive_grep", "session_archive_expand", ...(options?.excludeTools || []),
    ...(canDeliver === false && !profile ? [CHATBOX_TOOL] : []),
    ...(visibility?.getDesktopBlockedTools?.() || []), ...(profile ? [] : (visibility?.getBlockedTools() || []))]});
  if (profile) {
    const available = new Set(result.session.getAllTools().map(tool => tool.name));
    result.session.setActiveToolsByName([...coworkSubagentTools(profile), ...(options.customTools || []).map(tool => tool.name)]
      .filter(name => available.has(name)));
  }
  globalThis[Symbol.for("umeko:auxiliary-vision")]?.guardSession(result.session);
  // The community package binds children with {}. Relay supported confirmations
  // through the desktop while leaving genuinely headless contexts headless.
  const bind = result.session.bindExtensions.bind(result.session);
  result.session.bindExtensions = (options = {}) => {
    const host = permissionHost();
    return bind(host?.ui ? { ...options, uiContext: childPermissionUI(host.ui), mode: "rpc" } : options);
  };
  globalThis[Symbol.for("umeko:subagent-session")]?.(result.session, options);
  return result;
}

export class SettingsManager extends NativeSettingsManager {
  static create(...args) {
    const settings = NativeSettingsManager.create(...args);
    const applyRetry = () => {
      const retry = settings.getSettings().retry;
      const configuredMax = globalThis[Symbol.for("umeko:stream-retry-policy")]?.getMaxRetries?.();
      const maxRetries = typeof configuredMax === "number" ? configuredMax : NETWORK_RETRY.maxRetries;
      settings.applyOverrides({ httpIdleTimeoutMs: GATEWAY_HTTP_IDLE_TIMEOUT_MS, retry: { ...retry, ...NETWORK_RETRY, maxRetries,
        provider: { ...retry?.provider, maxRetries: 0 } } });
    };
    applyRetry();
    // The child's DefaultResourceLoader reloads these settings before creating
    // its session. Reapply only this instance's policy after that native read.
    const reload = settings.reload.bind(settings);
    settings.reload = async (...options) => { await reload(...options); applyRetry(); };
    return settings;
  }
}
