import { mcpNamespace } from '@earendil-works/pi-mcp';

const policyFields = new Set(['enabled', 'exposure', 'toolExposure', 'description']);

export function mcpEntriesForTools(loaded, tools, accepts = () => true) {
  return (loaded?.servers || []).filter(entry => tools.some(name =>
    accepts(name, entry) && name.startsWith(mcpNamespace(entry.name) + '__')))
    .map(entry => entry.config.exposure === 'hidden' ? entry : { ...entry, config: { ...entry.config, exposure: 'direct' } });
}

function connectionKey({ entry, cwd }) {
  const transport = Object.fromEntries(Object.entries(entry.config).filter(([key]) => !policyFields.has(key)));
  return JSON.stringify([entry.source, entry.name, cwd, transport], (_key, value) => {
    if (!value || typeof value !== 'object' || Array.isArray(value)) return value;
    return Object.fromEntries(Object.entries(value).sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0));
  });
}

export class McpConnectionPool {
  #entries = new Map();
  #closing = new Map();

  acquire(options, create) {
    const key = connectionKey(options);
    let entry = this.#entries.get(key);
    if (!entry) {
      entry = { leases: new Map(), ready: this.#closing.get(key) };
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
    const lease = new McpConnectionLease(options, entry.connection, entry.ready, async () => {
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
    return lease;
  }
}

class McpConnectionLease {
  #scope = new AbortController();
  #closing;
  #connection;
  #ready;
  #release;
  #onTools;
  #lastTools;

  constructor({ entry, onTools }, connection, ready, release) {
    this.entry = entry;
    this.#connection = connection;
    this.#ready = ready;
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
    await this.#ready;
    this.#scope.signal.throwIfAborted();
    const client = await this.#connection.getClient();
    this.#scope.signal.throwIfAborted();
    this.refreshTools();
    return client;
  }

  refreshTools() {
    if (this.#lastTools === this.tools) return;
    this.#lastTools = this.tools;
    this.#onTools?.(this);
  }

  async #request(method, args, options) {
    await this.#ready;
    const signal = this.#scope.signal;
    signal.throwIfAborted();
    return this.#connection[method](...args, {
      ...options, signal: options?.signal ? AbortSignal.any([signal, options.signal]) : signal,
    });
  }

  async callTool(name, args, options) { return this.#request('callTool', [name, args], options); }
  async readResource(uri, options) { return this.#request('readResource', [uri], options); }
  async resourcesPage(cursor, options) { return this.#request('resourcesPage', [cursor], options); }
  async resourceTemplatesPage(cursor, options) { return this.#request('resourceTemplatesPage', [cursor], options); }
  async allResources(options) { return this.#request('allResources', [], options); }
  async allResourceTemplates(options) { return this.#request('allResourceTemplates', [], options); }
  async reconnect() {
    await this.#ready;
    this.#scope.signal.throwIfAborted();
    return this.#connection.reconnect();
  }
  async signOut() {
    await this.#ready;
    this.#scope.signal.throwIfAborted();
    return this.#connection.signOut();
  }

  close() {
    this.#scope.abort();
    return this.#closing ??= this.#release();
  }
}
