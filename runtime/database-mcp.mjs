/*
 * The Database MCP server is deliberately lazy.  Loading a chat creates this
 * transport and completes the MCP handshake in memory.  A launcher is created
 * only when a tools/call message arrives, after the Python host has granted a
 * session-scoped daemon lease.
 */
import { spawn } from 'node:child_process';
import { randomUUID } from 'node:crypto';

export const DATABASE_SERVER_NAME = 'umeko_database';
export const DATABASE_TOOL_NAMES = ['add_data_file', 'list_data', 'data_status', 'ask'];
export const DATABASE_TOOLS = [
  {
    name: 'add_data_file',
    description: 'Add a spreadsheet or CSV file to the current Database session.',
    inputSchema: { type: 'object', properties: { path: { type: 'string' } }, required: ['path'], additionalProperties: false },
  },
  {
    name: 'list_data',
    description: 'List visible Database sources across session, project, and global scopes.',
    inputSchema: { type: 'object', properties: {}, additionalProperties: false },
  },
  {
    name: 'data_status',
    description: 'Inspect Database source build status.',
    inputSchema: { type: 'object', properties: { source: { type: 'string' }, scope: { type: 'string' } }, additionalProperties: false },
  },
  {
    name: 'ask',
    description: 'Ask a question about a visible Database source.',
    inputSchema: {
      type: 'object', properties: {
        question: { type: 'string' }, source: { type: 'string' }, run_id: { type: 'string' }, scope: { type: 'string' },
      }, required: ['question'], additionalProperties: false,
    },
  },
];

const jsonRpc = (id, result) => ({ jsonrpc: '2.0', id, result });
const jsonRpcError = (id, code, message, data) => ({ jsonrpc: '2.0', id, error: { code, message, ...(data === undefined ? {} : { data }) } });
const isRequest = message => message && Object.hasOwn(message, 'id');
const isCall = message => message?.method === 'tools/call';

/**
 * A tiny line-oriented child adapter.  Tests can inject a child transport or
 * send/receive functions, while production uses the bundled launcher process.
 */
function makeChild(options, descriptor) {
  if (typeof options.createChild === 'function') return options.createChild(descriptor);
  const launcher = descriptor.launcher || descriptor.command;
  if (!launcher) throw new Error('Database launcher is unavailable');
  const args = descriptor.args ?? (descriptor.engine ? [descriptor.engine] : []);
  const child = spawn(launcher, args, {
    cwd: descriptor.workspace || descriptor.cwd,
    env: { ...process.env, ...(descriptor.env || {}) },
    stdio: ['pipe', 'pipe', 'pipe'],
    windowsHide: true,
  });
  let buffer = '';
  const listeners = new Set();
  const errors = new Set();
  const closes = new Set();
  child.stdout.on('data', chunk => {
    buffer += String(chunk);
    for (;;) {
      const newline = buffer.indexOf('\n');
      if (newline < 0) break;
      const line = buffer.slice(0, newline).trim();
      buffer = buffer.slice(newline + 1);
      if (!line) continue;
      try { const message = JSON.parse(line); for (const fn of listeners) fn(message); }
      catch (error) { for (const fn of errors) fn(error); }
    }
  });
  child.on('error', error => { for (const fn of errors) fn(error); });
  child.on('close', () => { for (const fn of closes) fn(); });
  return {
    pid: child.pid,
    onMessage(fn) { listeners.add(fn); return () => listeners.delete(fn); },
    onError(fn) { errors.add(fn); return () => errors.delete(fn); },
    onClose(fn) { closes.add(fn); return () => closes.delete(fn); },
    async start() {},
    async send(message) {
      if (!child.stdin?.writable) throw new Error('Database launcher is closed');
      await new Promise((resolve, reject) => child.stdin.write(JSON.stringify(message) + '\n', error => error ? reject(error) : resolve()));
    },
    async close() {
      if (child.exitCode === null) child.kill();
      await new Promise(resolve => child.once('close', resolve));
    },
  };
}

export class LazyDatabaseMcpTransport {
  constructor(options = {}) {
    this.options = options;
    this.started = false;
    this.closed = false;
    this.materialized = false;
    this.child = null;
    this.childDisposers = [];
    this.pending = new Map();
    this.activation = null;
    this.activationId = null;
    this.activationRequestId = null;
    this.activationRequestId = null;
    this.nextInternalId = -1;
    this.messageListeners = new Set();
    this.errorListeners = new Set();
    this.closeListeners = new Set();
    this.closeEmitted = false;
  }

  onMessage(fn) { this.messageListeners.add(fn); return () => this.messageListeners.delete(fn); }
  onError(fn) { this.errorListeners.add(fn); return () => this.errorListeners.delete(fn); }
  onClose(fn) { this.closeListeners.add(fn); return () => this.closeListeners.delete(fn); }
  emitMessage(message) { for (const fn of this.messageListeners) fn(message); }
  emitError(error) { for (const fn of this.errorListeners) fn(error); }
  emitClose() {
    if (this.closeEmitted) return;
    this.closeEmitted = true;
    for (const fn of this.closeListeners) fn();
  }
  get pid() { return this.child?.pid; }

  async start() {
    if (this.closed) throw new Error('Database transport is closed');
    if (this.started) throw new Error('Database transport already started');
    this.started = true;
    // Intentionally no daemon or child process here.
  }

  async send(message, options = {}) {
    if (this.closed) throw new Error('Database transport is closed');
    if (this.handleControl(message)) return;
    if (message?.method === 'notifications/initialized' || message?.method === 'notifications/cancelled') {
      if (message.method === 'notifications/cancelled') this.#cancel(message.params?.requestId);
      if (this.materialized) await this.child?.send(message, options);
      return;
    }
    if (message?.method === 'initialize') {
      this.emitMessage(jsonRpc(message.id, {
        protocolVersion: message.params?.protocolVersion || '2025-06-18',
        capabilities: { tools: { listChanged: false } },
        serverInfo: { name: DATABASE_SERVER_NAME, version: '1.0.0' },
      }));
      return;
    }
    if (message?.method === 'ping') {
      this.emitMessage(jsonRpc(message.id, {}));
      return;
    }
    if (message?.method === 'tools/list') {
      this.emitMessage(jsonRpc(message.id, { tools: DATABASE_TOOLS }));
      return;
    }
    if (isCall(message)) {
      await this.#queueCall(message, options);
      return;
    }
    if (this.materialized) return this.child?.send(message, options);
    if (isRequest(message)) this.emitMessage(jsonRpcError(message.id, -32601, `Method not found: ${message.method}`));
  }

  /** Host-side response hook, useful when activation is fulfilled over bridge JSONL. */
  handleHostMessage(message) {
    if (!message || message.type !== 'database_activate_response' || message.id !== this.activationId) return false;
    if (message.error) this.activation?.reject(new Error(message.error));
    else this.activation?.resolve(message.descriptor || message);
    return true;
  }

  handleControl(message) {
    if (!message) return false;
    if (message.type === 'database_reset_transport') { void this.resetTransport(); return true; }
    if (message.type === 'database_rollback') { void this.rollback(); return true; }
    if (message.type === 'database_set_enabled' && message.enabled === false) { void this.close(); return true; }
    return false;
  }

  async resetTransport() {
    await this.#closeChild();
    this.materialized = false;
  }

  async rollback() {
    if (this.activationId) this.options.emit?.({ type: 'database_rollback', id: this.activationId });
    this.activation?.reject(new Error('Database activation cancelled'));
    this.activation = null;
    this.activationId = null;
    await this.#closeChild();
    this.materialized = false;
  }

  async close() {
    if (this.closed) return;
    this.closed = true;
    if (this.activation) await this.rollback();
    else await this.#closeChild();
    this.emitClose();
  }

  async #queueCall(message, options) {
    if (!this.materialized) {
      this.activationRequestId = message.id;
      await this.#activate(options?.signal);
      this.activationRequestId = null;
    }
    if (this.closed) throw new Error('Database transport is closed');
    await this.child.send(message, options);
  }

  async #activate(signal) {
    if (this.materialized) return;
    if (this.activation) return this.activation.promise;
    const id = randomUUID();
    this.activationId = id;
    const promise = Promise.withResolvers();
    this.activation = promise;
    const abort = () => { void this.rollback(); };
    signal?.addEventListener('abort', abort, { once: true });
    try {
      if (typeof this.options.activate === 'function') {
        promise.resolve(await this.options.activate({ id, signal }));
      } else {
        this.options.emit?.({ type: 'database_activate', id });
      }
      const descriptor = await promise.promise;
      if (this.closed || signal?.aborted) throw new Error('Database activation cancelled');
      this.child = makeChild(this.options, descriptor);
      this.childDisposers = [
        this.child.onMessage?.(message => this.#onChildMessage(message)),
        this.child.onError?.(error => this.emitError(error)),
        this.child.onClose?.(() => { this.materialized = false; }),
      ].filter(Boolean);
      await this.child.start?.();
      await this.#childInitialize();
      this.materialized = true;
    } finally {
      signal?.removeEventListener('abort', abort);
      this.activation = null;
      this.activationId = null;
    }
  }

  async #childInitialize() {
    const initializeId = this.nextInternalId--;
    const notification = this.nextInternalId--;
    const wait = new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error('Database launcher initialize timed out')), this.options.initializeTimeoutMs ?? 30000);
      this.pending.set(initializeId, { resolve: value => { clearTimeout(timer); resolve(value); }, reject });
    });
    await this.child.send({ jsonrpc: '2.0', id: initializeId, method: 'initialize', params: {
      protocolVersion: '2025-06-18', capabilities: {}, clientInfo: { name: 'umeko', version: '1.0.0' },
    }});
    await wait;
    await this.child.send({ jsonrpc: '2.0', method: 'notifications/initialized', params: {}, _internal: notification });
  }

  #onChildMessage(message) {
    const pending = message?.id !== undefined ? this.pending.get(message.id) : null;
    if (pending) {
      this.pending.delete(message.id);
      if (message.error) pending.reject(new Error(message.error.message || 'Database launcher request failed'));
      else pending.resolve(message.result);
      return;
    }
    this.emitMessage(message);
  }

  #cancel(requestId) {
    if (this.activation && (requestId === this.activationId || requestId === this.activationRequestId)) void this.rollback();
    if (this.materialized) void this.child?.send({ jsonrpc: '2.0', method: 'notifications/cancelled', params: { requestId } });
  }

  async #closeChild() {
    for (const dispose of this.childDisposers.splice(0)) dispose?.();
    const child = this.child;
    this.child = null;
    for (const [id, pending] of this.pending) pending.reject(new Error('Database launcher closed'));
    this.pending.clear();
    await child?.close?.().catch?.(() => {});
  }
}

export function createDatabaseEntry(options = {}) {
  return { name: DATABASE_SERVER_NAME, source: '<inline:database>', scope: 'extension', config: {
    command: '', args: [], cwd: options.workspace || '.', exposure: 'direct', timeout: 300,
  }};
}

export const databaseEntry = createDatabaseEntry;

export default LazyDatabaseMcpTransport;
