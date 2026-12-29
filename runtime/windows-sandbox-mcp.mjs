import { StdioTransport } from '@earendil-works/pi-mcp';
import { isMcpTool, McpConnectionPool, withDesktopMcpResult } from './mcp-connection-pool.mjs';
import { DATABASE_SERVER_NAME } from './database-mcp.mjs';

// Keep Pi's MCP client lifecycle, including its initialize/discovery handshake
// and its prohibition on retrying tool calls which may already have run.
export function createWindowsSandboxMcp({ createExtension, createTransport, prepareTransport, loadConfig,
    resolveEntry = entry => entry, platform = process.platform, registerCleanup, onCleanupError }) {
  const transports = new Set();
  const connectionPool = new McpConnectionPool();
  // Raw Pi sessions loaded from disk can be disposed without a shutdown event.
  registerCleanup?.(sessionId => {
    void connectionPool.releaseSession(sessionId).catch(error => onCleanupError?.(error));
  });
  let reconnecting = Promise.resolve();

  function deferredTransport(server, work, auth) {
    // Database is an internal in-memory transport. It must not be wrapped in
    // the ordinary Windows sandbox preparation path, which would eagerly
    // construct a child process before its first tools/call.
    if (platform !== 'win32' || 'url' in server.config || server.name === DATABASE_SERVER_NAME) return createTransport(server, work, auth);
    const listeners = { Message: new Set(), Error: new Set(), Close: new Set() };
    const shutdown = new AbortController();
    let inner, opening, closing, closed = false;
    const disposers = [];
    // Pi uses instanceof StdioTransport when collecting a failed server's stderr.
    // This placeholder never starts a process. Its methods wait for the prepared
    // transport below, while preserving that native diagnostic path.
    const wrapper = Object.assign(new StdioTransport({ command: '' }), {
      start() {
        opening ??= (async () => {
          inner = await prepareTransport(server, work, auth, shutdown.signal);
          if (closed) {
            await inner.close();
            return;
          }
          for (const kind of Object.keys(listeners)) {
            disposers.push(inner[`on${kind}`]((value) => {
              for (const listener of listeners[kind]) listener(value);
            }));
          }
          await inner.start();
        })();
        return opening;
      },
      async send(message, options) {
        await opening;
        if (closed) throw new Error('The MCP connection is changing its Windows sandbox policy.');
        return inner.send(message, options);
      },
      close() {
        if (closing) return closing;
        closed = true;
        shutdown.abort();
        transports.delete(wrapper);
        // Mark Pi's old client closed synchronously. The native reconnect waits
        // for process cleanup before it starts a fresh initialize handshake.
        for (const listener of listeners.Close) listener();
        for (const dispose of disposers) dispose();
        closing = (async () => {
          await inner?.close();
          await opening?.catch(() => {});
        })();
        return closing;
      },
      setProtocolVersion(version) { inner?.setProtocolVersion?.(version); },
    });
    Object.defineProperties(wrapper, {
      stderr: { get: () => inner?.stderr || '' },
      pid: { get: () => inner?.pid },
    });
    for (const kind of Object.keys(listeners)) {
      wrapper[`on${kind}`] = listener => {
        listeners[kind].add(listener);
        return () => listeners[kind].delete(listener);
      };
    }
    transports.add(wrapper);
    return wrapper;
  }

  const transportFor = (server, work, auth) => deferredTransport(resolveEntry(server), work, auth);
  const extensionFor = config => pi => {
    let projectTrusted = false;
    let sessionId;
    pi.on('tool_call', async event => {
      if (isMcpTool(event.toolName) || ['codemode', 'tool_search'].includes(event.toolName)) {
        // A second policy update may queue while the first reconnect finishes.
        let waiting;
        do { waiting = reconnecting; await waiting; } while (waiting !== reconnecting);
      }
    });
    createExtension({
      createTransport: transportFor,
      loadConfig(ctx) {
        const loaded = config(ctx);
        projectTrusted = loaded.projectTrusted === true;
        sessionId = ctx.sessionManager?.getSessionId();
        return loaded;
      },
      acquireConnection(options, create) {
        const transportEntry = resolveEntry(options.entry);
        return connectionPool.acquire({
          ...options, projectTrusted, transportEntry, sessionId,
          createTransport: (_server, work, auth) => deferredTransport(transportEntry, work, auth),
        }, create);
      },
    })(new Proxy(pi, { get(target, key) {
      return key === 'registerTool' ? tool => target.registerTool(withDesktopMcpResult(tool)) : target[key];
    } }));
  };

  function invalidate() {
    if (platform !== 'win32') return Promise.resolve();
    const closing = Promise.allSettled([...transports].map(transport => transport.close()));
    reconnecting = reconnecting.catch(() => {}).then(async () => {
      await closing;
      await connectionPool.reconnectLocalEntries();
    });
    return reconnecting;
  }

  return { extension: extensionFor(loadConfig), extensionFor, invalidate, createTransport: transportFor };
}
