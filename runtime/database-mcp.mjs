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
  // Keep bytes until a complete newline is present.  Decoding each complete
  // line avoids corrupting a multi-byte UTF-8 code point split across reads.
  let buffer = Buffer.alloc(0);
  const listeners = new Set();
  const errors = new Set();
  const closes = new Set();
  child.stdout.on('data', chunk => {
    const bytes = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk);
    buffer = Buffer.concat([buffer, bytes]);
    for (;;) {
      const newline = buffer.indexOf(0x0a);
      if (newline < 0) break;
      const line = buffer.subarray(0, newline).toString('utf8').trim();
      buffer = buffer.slice(newline + 1);
      if (!line) continue;
      try { const message = JSON.parse(line); for (const fn of listeners) fn(message); }
      catch (error) { for (const fn of errors) fn(error); }
    }
  });
  // A daemon may write diagnostics while stdout is carrying JSON-RPC. Drain
  // stderr continuously so it cannot fill the pipe and deadlock the child.
  child.stderr?.resume?.();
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
    async close(timeoutMs = options.closeTimeoutMs ?? 3000) {
      if (child.exitCode !== null || child.signalCode) return;
      const closed = new Promise(resolve => child.once('close', resolve));
      child.kill();
      let timer;
      await Promise.race([
        closed,
        new Promise(resolve => { timer = setTimeout(resolve, timeoutMs); }),
      ]);
      clearTimeout(timer);
      if (child.exitCode === null && !child.signalCode) {
        try { child.kill('SIGKILL'); } catch {}
        await Promise.race([closed, new Promise(resolve => setTimeout(resolve, 250))]);
      }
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
    this.activationRequestIds = new Set();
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
    if (message.error) this.activation?.rejectDescriptor(new Error(message.error?.message || message.error));
    else this.activation?.resolveDescriptor(message.descriptor || message);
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
    this.#abortActivation(new Error('Database transport reset'));
    await this.#closeChild();
    this.materialized = false;
  }

  async rollback() {
    this.#abortActivation(new Error('Database activation cancelled'));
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
      this.activationRequestIds.add(message.id);
      try {
        await this.#activate(options?.signal);
      } finally {
        this.activationRequestIds.delete(message.id);
      }
    }
    if (this.closed) throw new Error('Database transport is closed');
    await this.child.send(message, options);
  }

  async #activate(signal) {
    if (this.materialized) return;
    if (this.activation) return this.activation.promise;
    const id = randomUUID();
    const ready = Promise.withResolvers();
    // The first caller awaits this async method directly while concurrent
    // callers await ``activation.promise``. Mark the shared rejection handled
    // so a reset/init failure cannot become an unhandled-rejection event.
    ready.promise.catch(() => {});
    const activationDescriptor = Promise.withResolvers();
    const controller = new AbortController();
    this.activationId = id;
    this.activation = {
      id, promise: ready.promise, resolveDescriptor: activationDescriptor.resolve,
      rejectDescriptor: activationDescriptor.reject, reject: ready.reject,
      controller, rollbackEmitted: false,
    };
    const abort = () => controller.abort(signal?.reason || new Error('Database activation cancelled'));
    signal?.addEventListener('abort', abort, { once: true });
    try {
      if (typeof this.options.activate === 'function') {
        const descriptor = await this.options.activate({ id, signal: controller.signal });
        if (!this.activation || this.activation.id !== id) throw new Error('Database activation cancelled');
        this.activation.resolveDescriptor(descriptor);
      } else {
        this.options.emit?.({ type: 'database_activate', id });
      }
      const launchDescriptor = await activationDescriptor.promise;
      if (this.closed || controller.signal.aborted || !this.activation || this.activation.id !== id) {
        throw new Error('Database activation cancelled');
      }
      this.child = makeChild(this.options, launchDescriptor);
      this.childDisposers = [
        this.child.onMessage?.(message => this.#onChildMessage(message)),
        this.child.onError?.(error => this.emitError(error)),
        this.child.onClose?.(() => {
          this.materialized = false;
          this.#rejectPending(new Error('Database launcher closed'));
        }),
      ].filter(Boolean);
      await this.child.start?.();
      await this.#childInitialize();
      this.materialized = true;
      ready.resolve();
    } catch (error) {
      if (this.activation?.id === id) {
        this.#emitRollback(id);
        activationDescriptor.reject(error);
        ready.reject(error);
      }
      await this.#closeChild();
      throw error;
    } finally {
      signal?.removeEventListener('abort', abort);
      if (this.activation?.id === id) {
        this.activation = null;
        this.activationId = null;
      }
    }
  }

  async #childInitialize() {
    const initializeId = this.nextInternalId--;
    const wait = new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error('Database launcher initialize timed out')), this.options.initializeTimeoutMs ?? 30000);
      this.pending.set(initializeId, {
        resolve: value => { clearTimeout(timer); this.pending.delete(initializeId); resolve(value); },
        reject: error => { clearTimeout(timer); this.pending.delete(initializeId); reject(error); },
      });
    });
    try {
      await this.child.send({ jsonrpc: '2.0', id: initializeId, method: 'initialize', params: {
        protocolVersion: '2025-06-18', capabilities: {}, clientInfo: { name: 'umeko', version: '1.0.0' },
      }});
      await wait;
      await this.child.send({ jsonrpc: '2.0', method: 'notifications/initialized', params: {} });
    } finally {
      this.pending.delete(initializeId);
    }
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
    if (this.activation && (requestId === this.activationId || this.activationRequestIds.has(requestId))) void this.rollback();
    if (this.materialized) void this.child?.send({ jsonrpc: '2.0', method: 'notifications/cancelled', params: { requestId } });
  }

  #emitRollback(id) {
    if (this.activation?.rollbackEmitted) return;
    if (this.activation) this.activation.rollbackEmitted = true;
    this.options.emit?.({ type: 'database_rollback', id });
  }

  #abortActivation(error) {
    const activation = this.activation;
    if (!activation) return;
    this.#emitRollback(activation.id);
    activation.controller.abort(error);
    activation.rejectDescriptor(error);
    activation.reject(error);
  }

  #rejectPending(error) {
    for (const [id, pending] of this.pending) {
      this.pending.delete(id);
      pending.reject(error);
    }
  }

  async #closeChild() {
    for (const dispose of this.childDisposers.splice(0)) dispose?.();
    const child = this.child;
    this.child = null;
    this.#rejectPending(new Error('Database launcher closed'));
    if (!child?.close) return;
    const timeout = this.options.closeTimeoutMs ?? 3000;
    await Promise.race([
      Promise.resolve().then(() => child.close(timeout)).catch(() => {}),
      new Promise(resolve => setTimeout(resolve, timeout)),
    ]);
  }
}

export function createDatabaseEntry(options = {}) {
  return { name: DATABASE_SERVER_NAME, source: '<inline:database>', scope: 'extension', config: {
    command: '', args: [], cwd: options.workspace || '.', exposure: 'direct', timeout: 300,
  }};
}

export const databaseEntry = createDatabaseEntry;

export default LazyDatabaseMcpTransport;
