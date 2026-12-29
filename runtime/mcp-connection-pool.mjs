import { mcpNamespace } from '@earendil-works/pi-mcp';
import { resolve } from 'node:path';
import { AsyncLocalStorage } from 'node:async_hooks';

// Pi removes _meta before exposing a result to scripts. Capture only UI data
// in the matching desktop call, even for overlapping calls on one transport.
const desktopCall = new AsyncLocalStorage();

function boundedJson(value, bytes, desktop = false) {
  if (!desktop && (!value || typeof value !== 'object' || Array.isArray(value))) return;
  // Check before serialization: a very deep or large reply must not force a
  // second unbounded allocation. Never truncate a JSON object mid-field.
  let remaining = bytes;
  function fits(item, depth) {
    if (depth > 24 || --remaining < 0) return false;
    if (typeof item === 'string') return (remaining -= item.length) >= 0 && (desktop || item.isWellFormed());
    if (typeof item === 'number') return Number.isFinite(item);
    if (item === null || typeof item === 'boolean') return true;
    if (typeof item !== 'object') return false;
    if (Array.isArray(item) && item.length > remaining) return false;
    for (const key in item) {
      if (!Object.hasOwn(item, key)) continue;
      if ((remaining -= key.length) < 0 || (!desktop && !key.isWellFormed()) || !fits(item[key], depth + 1)) return false;
    }
    return true;
  }
  try {
    if (!fits(value, 0)) return;
    const safe = desktop ? desktopValue(value) : value;
    if (Buffer.byteLength(JSON.stringify(safe)) <= bytes) return safe;
  } catch { /* Optional metadata cannot invalidate a completed call. */ }
}

function desktopValue(value) {
  if (typeof value === 'string') return value.toWellFormed();
  if (Number.isInteger(value) && !Number.isSafeInteger(value)) return String(value);
  if (Array.isArray(value)) return value.map(desktopValue);
  if (value && typeof value === 'object')
    return Object.fromEntries(Object.entries(value).map(([k, v]) => [k.toWellFormed(), desktopValue(v)]));
  return value;
}

function isOrigin(value) {
  if (typeof value !== 'string' || !/^(?:https?|wss?):\/\/(?:\*\.)?[\w.-]+(?::\d+)?\/?$/i.test(value)) return false;
  return URL.canParse(value);
}

// Never copy the server's arbitrary _meta bag, even inside UI or CSP.
function desktopUi(ui) {
  if (!ui || typeof ui !== 'object' || Array.isArray(ui)) return;
  const result = {};
  const { resourceUri, visibility, prefersBorder, csp } = ui;
  if (typeof resourceUri === 'string' && resourceUri.length <= 8192 && resourceUri.isWellFormed() &&
      /^ui:\/\/[^\s@/?#]+(?:\/[^\s?#]*)?$/.test(resourceUri) && URL.canParse(resourceUri))
    result.resourceUri = resourceUri;
  if (Array.isArray(visibility) && visibility.length <= 2 && visibility.every(v => v === 'app' || v === 'model'))
    result.visibility = visibility;
  if (typeof prefersBorder === 'boolean') result.prefersBorder = prefersBorder;
  for (const key of ['connectDomains', 'resourceDomains', 'frameDomains', 'baseUriDomains']) {
    const origins = csp?.[key];
    if (Array.isArray(origins) && origins.length <= 8192 / 8 && origins.every(isOrigin))
      (result.csp ??= {})[key] = origins;
  }
  if (Object.keys(result).length) return boundedJson(result, 8192);
}

export function desktopMcp(metadata) {
  const ui = desktopUi(metadata?._meta?.ui);
  const structuredContent = boundedJson(metadata?.structuredContent, 64 * 1024, true);
  if (!ui && structuredContent === undefined) return;
  return { ...(ui && { _meta: { ui } }), ...(structuredContent !== undefined && { structuredContent }) };
}

// Database owns a separate SQL/CSV trace, outside ordinary tool previews.
// Leave room for the envelope and arguments under the 16 MiB event limit.
export function databaseTraceResult(raw) {
  const data = Array.isArray(raw?.content) ? raw.structuredContent : raw;
  return boundedJson(data, 8 * 1024 * 1024) ?? { status: 'failed', error: 'Invalid or oversized Database trace' };
}

// Pi already limits converted MCP text by bytes. Apply the tighter character
// budget after conversion, retaining the tail with any full-output pointer.
function limitModelText(result) {
  const text = result.content.filter(block => block.type === 'text').map(block => block.text).join('\n');
  if (text.length <= 8192 && text.isWellFormed()) return result;
  const marker = '\n… [truncated] …\n';
  const clipped = text.length > 8192;
  const preview = clipped ? text.slice(0, 4096).replace(/[\uD800-\uDBFF]$/, '') + marker +
    text.slice(-(4096 - marker.length)).replace(/^[\uDC00-\uDFFF]/, '') : text;
  return { ...result, content: [{ type: 'text', text: preview.toWellFormed() },
    ...result.content.filter(block => block.type !== 'text')],
    details: { ...result.details, ...(clipped && { truncated: true }) } };
}

export function withDesktopMcpResult(tool) {
  if (!tool.name.startsWith('mcp__')) return tool;
  return { ...tool, async execute(...args) {
    const call = {};
    const result = limitModelText(await desktopCall.run(call, () => tool.execute(...args)));
    if (tool.name.startsWith('mcp__umeko_database__')) return result;
    const mcp = desktopMcp({ _meta: { ui: call.ui }, structuredContent: result.structuredContent?.structuredContent });
    if (!mcp) return result;
    return { ...result, details: { ...result.details, umekoMcp: mcp } };
  } };
}

const policyFields = new Set(['enabled', 'exposure', 'toolExposure', 'description']);
const resourceTools = new Set(['list_mcp_resources', 'list_mcp_resource_templates', 'read_mcp_resource']);

export const restoredMcpToolsKey = Symbol.for('umeko:restored-mcp-tools');

export function isMcpTool(name) {
  return typeof name === 'string' && (name.startsWith('mcp__') || resourceTools.has(name));
}

export function mcpEntriesForTools(loaded, tools, registeredServers = new Map()) {
  const entries = loaded?.servers || [];
  const selected = new Set();
  for (const name of tools) {
    const registered = registeredServers.get(name);
    if (registered) {
      selected.add(registered);
    } else if (name.startsWith('mcp__')) {
      // Explicit tools can be configured before the parent discovers them.
      const matches = entries.filter(entry => name.startsWith(mcpNamespace(entry.name) + '__'));
      if (matches.length === 1) selected.add(matches[0].name);
    }
  }
  return entries.filter(entry => selected.has(entry.name))
    .map(entry => entry.config.exposure === 'hidden' ? entry : { ...entry, config: { ...entry.config, exposure: 'direct' } });
}

function projectMcpTrust(ctx, parentCwd, trustStore) {
  if (!ctx.isProjectTrusted()) return false;
  if (parentCwd === undefined) return true;
  const decision = trustStore.get(ctx.cwd);
  return decision ?? (resolve(ctx.cwd) === resolve(parentCwd));
}

export function loadMcpForContext(loadConfig, ctx, { agentDir, parentCwd, safeMode, trustStore }) {
  const projectTrusted = !safeMode && projectMcpTrust(ctx, parentCwd, trustStore);
  return { ...loadConfig({ agentDir, cwd: ctx.cwd, projectTrusted }), projectTrusted };
}

export function withMcpToolAllowlist(pi, allowed, registeredServers = new Map()) {
  return new Proxy(pi, { get(target, key) {
    if (key === 'getMcpServers') return () => [];
    if (key === 'registerTool') return tool => {
      const server = registeredServers.get(tool.name);
      if (allowed.has(tool.name) && (!server || tool.namespace?.aliases?.includes(server)))
        target.registerTool(tool.exposure === 'hidden' ? tool : { ...tool, exposure: 'direct' });
    };
    return target[key];
  } });
}

function connectionKey({ entry, transportEntry = entry, cwd, projectTrusted }) {
  // The Database transport owns a session-scoped daemon lease and credentials.
  // Sharing it would leak RUBIK_SESSION_TOKEN, grants, and export directories
  // across chats that happen to use the same workspace.
  if (entry?.name === 'umeko_database' || transportEntry?.name === 'umeko_database') return Symbol();
  const config = transportEntry.config;
  // 凭据和动态环境由各会话按原有规则解析。
  if ('url' in config || config.auth ||
      Object.values(config.env ?? {}).some(value => typeof value !== 'string' || value.startsWith('!') || value.includes('$'))) {
    return Symbol();
  }
  const transport = Object.fromEntries(Object.entries(config).filter(([key]) => !policyFields.has(key)));
  return JSON.stringify([entry.source, entry.name, resolve(cwd), projectTrusted === true, transport], (_key, value) => {
    if (!value || typeof value !== 'object' || Array.isArray(value)) return value;
    return Object.fromEntries(Object.entries(value).sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0));
  });
}

async function waitForLease(signal, start) {
  signal.throwIfAborted();
  let onAbort;
  const stopped = new Promise((_, reject) => {
    onAbort = () => reject(signal.reason);
    signal.addEventListener('abort', onAbort, { once: true });
  });
  try {
    const result = await Promise.race([stopped, Promise.resolve().then(() => {
      signal.throwIfAborted();
      return start();
    })]);
    signal.throwIfAborted();
    return result;
  } finally {
    signal.removeEventListener('abort', onAbort);
  }
}

export class McpConnectionPool {
  #entries = new Map();
  #closing = new Map();
  #sessionLeases = new Map();

  acquire(options, create) {
    let key = connectionKey(options);
    let entry = this.#entries.get(key);
    if (entry?.changing) {
      key = Symbol();
      entry = undefined;
    }
    if (!entry) {
      entry = { leases: new Map(), ready: this.#closing.get(key), local: 'command' in options.entry.config };
      const notify = method => {
        for (const [lease, callbacks] of entry.leases) {
          if (method === 'onTools') lease.refreshTools();
          else callbacks.onChange?.(lease);
        }
      };
      entry.connection = create({
        ...options,
        onTools: () => notify('onTools'),
        onChange: () => notify('onChange'),
      });
      this.#entries.set(key, entry);
    }
    const exclusive = method => {
      if (entry.leases.size !== 1) throw new Error('The MCP connection is in use by other sessions.');
      return this.#change(entry, method);
    };
    const { sessionId } = options;
    const lease = new McpConnectionLease(options, entry.connection, entry.ready, exclusive, async () => {
      const owned = this.#sessionLeases.get(sessionId);
      if (owned?.delete(lease) && !owned.size) this.#sessionLeases.delete(sessionId);
      entry.leases.delete(lease);
      if (entry.leases.size === 0) {
        this.#entries.delete(key);
        const finished = Promise.all([entry.ready, entry.connection.close()]);
        this.#closing.set(key, finished);
        try { await finished; }
        finally { if (this.#closing.get(key) === finished) this.#closing.delete(key); }
      }
    });
    entry.leases.set(lease, { onChange: options.onChange });
    if (sessionId) {
      if (!this.#sessionLeases.has(sessionId)) this.#sessionLeases.set(sessionId, new Set());
      this.#sessionLeases.get(sessionId).add(lease);
    }
    return lease;
  }

  async releaseSession(sessionId) {
    const leases = this.#sessionLeases.get(sessionId);
    if (leases) await Promise.all([...leases].map(lease => lease.close()));
  }

  #change(entry, method) {
    const previous = entry.changing;
    const next = Promise.resolve(previous).catch(() => {}).then(async () => {
      await entry.ready;
      if (entry.leases.size) return entry.connection[method]();
    });
    entry.changing = next;
    const clear = () => { if (entry.changing === next) entry.changing = undefined; };
    next.then(clear, clear);
    return next;
  }

  async reconnectLocalEntries() {
    const entries = [...this.#entries.values()].filter(entry => entry.local);
    // 各连接的初始化和错误状态仍由原生运行时维护。
    await Promise.allSettled(entries.map(entry => this.#change(entry, 'reconnect')));
  }
}

class McpConnectionLease {
  #scope = new AbortController();
  #closing;
  #connection;
  #ready;
  #exclusive;
  #release;
  #onTools;
  #lastTools;

  constructor({ entry, onTools }, connection, ready, exclusive, release) {
    this.entry = entry;
    this.#connection = connection;
    this.#ready = ready;
    this.#exclusive = exclusive;
    this.#release = release;
    this.#onTools = onTools;
  }

  get name() { return this.entry.name; }
  get state() { return this.#scope.signal.aborted ? 'closed' : this.#connection.state; }
  get error() { return this.#connection.error; }
  get tools() { return this.#connection.tools; }
  get hasResources() { return this.#connection.hasResources; }
  get instructions() { return this.#connection.instructions; }
  get timeoutMs() { return this.#connection.timeoutMs; }
  get oauthUrl() { return this.#connection.oauthUrl; }
  get challenge() { return this.#connection.challenge; }
  set challenge(value) { this.#connection.challenge = value; }
  oauthSettings() { return this.#connection.oauthSettings(); }

  async getClient() {
    const client = await waitForLease(this.#scope.signal, async () => {
      await this.#ready;
      this.#scope.signal.throwIfAborted();
      return this.#connection.getClient();
    });
    this.refreshTools();
    return client;
  }

  refreshTools() {
    if (this.#lastTools === this.tools) return;
    this.#lastTools = this.tools;
    this.#onTools?.(this);
  }

  async #request(method, args, options) {
    const scope = this.#scope.signal;
    const signal = options?.signal ? AbortSignal.any([scope, options.signal]) : scope;
    return waitForLease(signal, async () => {
      await this.#ready;
      signal.throwIfAborted();
      return this.#connection[method](...args, { ...options, signal });
    });
  }

  async callTool(name, args, options) {
    const result = await this.#request('callTool', [name, args], options);
    const call = desktopCall.getStore();
    if (call) call.ui = result?._meta?.ui;
    return result;
  }
  async readResource(uri, options) { return this.#request('readResource', [uri], options); }
  async resourcesPage(cursor, options) { return this.#request('resourcesPage', [cursor], options); }
  async resourceTemplatesPage(cursor, options) { return this.#request('resourceTemplatesPage', [cursor], options); }
  async allResources(options) { return this.#request('allResources', [], options); }
  async allResourceTemplates(options) { return this.#request('allResourceTemplates', [], options); }
  async reconnect() {
    await this.#ready;
    this.#scope.signal.throwIfAborted();
    return this.#exclusive('reconnect');
  }
  async signOut() {
    await this.#ready;
    this.#scope.signal.throwIfAborted();
    return this.#exclusive('signOut');
  }

  close() {
    this.#scope.abort();
    return this.#closing ??= this.#release();
  }
}
