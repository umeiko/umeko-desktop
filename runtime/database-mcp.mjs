/*
 * The Database MCP server is deliberately lazy.  Loading a chat creates this
 * transport and completes the MCP handshake in memory.  A launcher is created
 * only when a tools/call message arrives, after the Python host has granted a
 * session-scoped daemon lease.
 */
import { spawn } from 'node:child_process';
import { randomUUID } from 'node:crypto';

export const DATABASE_SERVER_NAME = 'umeko_database';
export const DATABASE_TOOL_NAMES = ['add_data_file', 'data_status', 'list_data', 'ask'];
export const DATABASE_TOOLS_V030 = [
  {
    name: 'add_data_file',
    description: '学习本地 Excel 或 CSV 文件，传入附件的绝对路径。',
    inputSchema: { properties: { path: { title: 'Path', type: 'string' } }, required: ['path'], title: 'add_data_fileArguments', type: 'object' },
    outputSchema: { properties: { result: { title: 'Result', type: 'string' } }, required: ['result'], title: 'add_data_fileOutput', type: 'object' },
  },
  {
    name: 'data_status',
    description: '返回学习进度，默认最近添加的数据。',
    inputSchema: { properties: { source: { anyOf: [{ type: 'string' }, { type: 'null' }], default: null, title: 'Source' }, scope: { anyOf: [{ enum: ['session', 'project', 'global'], type: 'string' }, { type: 'null' }], default: null, title: 'Scope' } }, title: 'data_statusArguments', type: 'object' },
    outputSchema: {
      $defs: {
        FileInfo: { additionalProperties: false, properties: {
          file: { title: 'File', type: 'string' },
          source_id: { anyOf: [{ type: 'string' }, { type: 'null' }], title: 'Source Id' },
          state: { enum: ['received', 'reading', 'learning', 'resuming', 'rebuilding', 'ready', 'paused', 'failed'], title: 'State', type: 'string' },
          progress: { anyOf: [{ maximum: 100, minimum: 0, type: 'integer' }, { type: 'null' }], title: 'Progress' },
          error_code: { anyOf: [{ enum: ['file_error', 'build_error', 'chat_model_required'], type: 'string' }, { type: 'null' }], title: 'Error Code' },
          scope: { anyOf: [{ enum: ['session', 'project', 'global'], type: 'string' }, { type: 'null' }], default: null, title: 'Scope' },
          scope_id: { anyOf: [{ type: 'string' }, { type: 'null' }], default: null, title: 'Scope Id' },
          starters: { items: { type: 'string' }, maxItems: 5, title: 'Starters', type: 'array' },
        }, required: ['file', 'source_id', 'state', 'progress', 'error_code', 'starters'], title: 'FileInfo', type: 'object' },
        Versions: { additionalProperties: false, properties: {
          engine: { anyOf: [{ type: 'string' }, { type: 'null' }], title: 'Engine' },
          bridge: { const: '0.3.0', title: 'Bridge', type: 'string' },
          schema: { anyOf: [{ type: 'integer' }, { type: 'null' }], title: 'Schema' },
          embed_model: { title: 'Embed Model', type: 'string' },
        }, required: ['engine', 'bridge', 'schema', 'embed_model'], title: 'Versions', type: 'object' },
      },
      additionalProperties: false,
      properties: {
        file: { anyOf: [{ $ref: '#/$defs/FileInfo' }, { type: 'null' }] },
        error_code: { anyOf: [{ enum: ['source_not_found', 'ambiguous_source'], type: 'string' }, { type: 'null' }], title: 'Error Code' },
        candidates: { anyOf: [{ items: { additionalProperties: true, type: 'object' }, type: 'array' }, { type: 'null' }], default: null, title: 'Candidates' },
        versions: { $ref: '#/$defs/Versions' },
      },
      required: ['file', 'error_code', 'versions'], title: 'Status', type: 'object',
    },
  },
  {
    name: 'list_data',
    description: '列出可以引用的数据源、文件名和进度。',
    inputSchema: { properties: {}, title: 'list_dataArguments', type: 'object' },
    outputSchema: { properties: { result: { anyOf: [{ items: { additionalProperties: true, type: 'object' }, type: 'array' }, { type: 'string' }], title: 'Result' } }, required: ['result'], title: 'list_dataOutput', type: 'object' },
  },
  {
    name: 'ask',
    description: '提问，或用 run_id 回答澄清问题。返回所用文件、答案、SQL 和完整 CSV 路径。',
    inputSchema: { properties: {
      question: { title: 'Question', type: 'string' },
      source: { anyOf: [{ type: 'string' }, { type: 'null' }], default: null, title: 'Source' },
      run_id: { anyOf: [{ type: 'string' }, { type: 'null' }], default: null, title: 'Run Id' },
      scope: { anyOf: [{ enum: ['session', 'project', 'global'], type: 'string' }, { type: 'null' }], default: null, title: 'Scope' },
    }, required: ['question'], title: 'askArguments', type: 'object' },
  },
];

// v0.4.0 keeps every v0.3.0 tool schema stable except for the bridge version
// marker and the explicit multi-source selection fields on ask.  Keep the
// object literal here so discovery stays byte-for-byte comparable with the
// published slim_stdio adapter.
export const DATABASE_TOOLS_V040 = [
  ...structuredClone(DATABASE_TOOLS_V030.slice(0, 3)),
  {
    ...DATABASE_TOOLS_V030[3],
    inputSchema: {
      ...DATABASE_TOOLS_V030[3].inputSchema,
      properties: {
        ...DATABASE_TOOLS_V030[3].inputSchema.properties,
        sources: { anyOf: [{ items: { type: 'string' }, type: 'array' }, { type: 'null' }], default: null, title: 'Sources' },
        selection: { anyOf: [{ const: 'all_ready', type: 'string' }, { type: 'null' }], default: null, title: 'Selection' },
      },
    },
  },
];
DATABASE_TOOLS_V040[1].outputSchema.$defs.Versions.properties.bridge = { title: 'Bridge', type: 'string' };

// Backwards-compatible import for callers that only need the v0.3.0 schema.
export const DATABASE_TOOLS = DATABASE_TOOLS_V030;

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
    this.supportsMultisourceAsk = options.supportsMultisourceAsk === true;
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
        serverInfo: { name: DATABASE_SERVER_NAME, version: this.supportsMultisourceAsk ? '0.4.0' : '0.3.0' },
      }));
      return;
    }
    if (message?.method === 'ping') {
      this.emitMessage(jsonRpc(message.id, {}));
      return;
    }
    if (message?.method === 'tools/list') {
      this.emitMessage(jsonRpc(message.id, { tools: this.supportsMultisourceAsk ? DATABASE_TOOLS_V040 : DATABASE_TOOLS_V030 }));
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
    await this.child.send(this.#withTargetSource(message), options);
  }

  #withTargetSource(message) {
    const target = this.options.getTargetSource?.();
    if (!target || message?.method !== 'tools/call' || message.params?.name !== 'ask') return message;
    const sourceEmpty = message.params.arguments?.source === undefined ||
      message.params.arguments?.source === null || message.params.arguments?.source === '';
    const scopeEmpty = message.params.arguments?.scope === undefined ||
      message.params.arguments?.scope === null || message.params.arguments?.scope === '';
    const args = message.params.arguments || {};
    // A staged starter target only applies to the legacy single-source form.
    // Injecting source beside explicit multi-source selection is rejected by
    // the v0.4 scope resolver as invalid_selection.
    if (!sourceEmpty || !target.sourceId || args.sources != null || args.selection != null) return message;
    const argumentsValue = { ...message.params.arguments, source: target.sourceId };
    if (scopeEmpty && target.scope) argumentsValue.scope = target.scope;
    return { ...message, params: { ...message.params, arguments: argumentsValue } };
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
