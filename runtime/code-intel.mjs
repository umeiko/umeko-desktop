import { execFile, spawn } from "node:child_process";
import { existsSync } from "node:fs";
import { lstat, mkdir, mkdtemp, readdir, realpath, rm, writeFile } from "node:fs/promises";
import { basename, delimiter, dirname, extname, isAbsolute, join, relative, resolve, sep } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { Type } from "typebox";

const windows = process.platform === "win32";
const runtime =
  basename(dirname(import.meta.dirname)) === "releases"
    ? dirname(dirname(import.meta.dirname))
    : import.meta.dirname;
const root = dirname(runtime);
const binary = join("code-intel", windows ? "umeko-code-intel.exe" : "umeko-code-intel");
const helper = [process.env.UMEKO_CODE_INTEL, join(root, binary), join(root, "build", binary)].find(
  (file) => file && isAbsolute(file) && existsSync(file),
);

function localServer(extension) {
  const spec =
    extension === ".go"
      ? ["gopls", "go", "serve"]
      : extension === ".py"
        ? ["pyright-langserver", "python", "--stdio"]
        : {
            ".ts": "typescript",
            ".tsx": "typescriptreact",
            ".js": "javascript",
            ".jsx": "javascriptreact",
            ".mjs": "javascript",
            ".cjs": "javascript",
          }[extension];
  if (!spec) return;
  const [name, language, arg] = Array.isArray(spec) ? spec : ["typescript-language-server", spec, "--stdio"];
  for (const dir of (process.env.PATH || "").split(delimiter).filter(isAbsolute)) {
    const file = join(dir, name + (windows ? ".exe" : ""));
    if (existsSync(file)) return { command: [file, arg], language };
    if (windows && name !== "gopls") {
      const script = join(
        dir,
        "node_modules",
        ...(language === "python" ? ["pyright", "langserver.index.js"] : [name, "lib", "cli.mjs"]),
      );
      if (existsSync(script)) return { command: [process.execPath, script, arg], language };
    }
  }
}

// One initialize/open/references exchange. Never wait on a hung server or
// keep a server alive between calls.
async function references(command, cwd, languageId, uri, text, position, signal, timeout = 3500) {
  const env = {
    ...process.env,
    HOME: cwd,
    USERPROFILE: cwd,
    APPDATA: cwd,
    LOCALAPPDATA: cwd,
    TMP: cwd,
    TEMP: cwd,
    TMPDIR: cwd,
    XDG_CACHE_HOME: cwd,
    XDG_CONFIG_HOME: cwd,
    GOCACHE: cwd,
    GOPATH: cwd,
    GOMODCACHE: join(cwd, "modules"),
    GOPROXY: "off",
    GOSUMDB: "off",
    GOTOOLCHAIN: "local",
    GOFLAGS: "-mod=readonly",
    GOENV: "off",
    GOWORK: "off",
    npm_config_offline: "true",
  };
  const [file, ...args] = windows ? [helper, "--server", ...command] : command;
  const child = spawn(file, args, {
    cwd,
    env,
    windowsHide: true,
    detached: !windows,
    stdio: ["pipe", "pipe", "ignore"],
  });
  const closed = new Promise((resolve) => child.once("close", resolve));
  let timer, abort;
  try {
    return await new Promise((resolve, reject) => {
      abort = () => resolve(null);
      timer = setTimeout(abort, timeout);
      child.on("error", reject);
      child.stdin.on("error", reject);
      child.stdout.on("error", reject);
      child.once("exit", abort);
      signal?.addEventListener("abort", abort, { once: true });
      if (signal?.aborted) return abort();
      function send(message) {
        const body = JSON.stringify({ jsonrpc: "2.0", ...message });
        child.stdin.write("Content-Length: " + Buffer.byteLength(body) + "\r\n\r\n" + body);
      }
      let buffer = Buffer.alloc(0),
        received = 0,
        initialized = false;
      child.stdout.on("data", (chunk) => {
        received += chunk.length;
        if (received > 2 ** 20) return abort();
        buffer = Buffer.concat([buffer, chunk]);
        try {
          for (;;) {
            const split = buffer.indexOf("\r\n\r\n");
            if (split < 0) return;
            const size = Number(/Content-Length:\s*(\d+)/i.exec(buffer.toString("ascii", 0, split))?.[1]);
            if (!size) return abort();
            const end = split + 4 + size;
            if (buffer.length < end) return;
            const message = JSON.parse(buffer.toString("utf8", split + 4, end));
            buffer = buffer.subarray(end);
            if (message.method) {
              if (message.id != null) send({ id: message.id, result: null });
            } else if (message.error) return abort();
            else if (message.id === 1 && !initialized) {
              initialized = true;
              send({ method: "initialized", params: {} });
              send({
                method: "textDocument/didOpen",
                params: { textDocument: { uri, languageId, version: 1, text } },
              });
              send({
                id: 2,
                method: "textDocument/references",
                params: { textDocument: { uri }, position, context: { includeDeclaration: true } },
              });
            } else if (message.id === 2) return resolve(message.result);
          }
        } catch {
          abort();
        }
      });
      send({
        id: 1,
        method: "initialize",
        params: {
          processId: process.pid,
          rootUri: pathToFileURL(cwd).href,
          capabilities: {},
          initializationOptions:
            languageId.startsWith("typescript") || languageId.startsWith("javascript")
              ? { disableAutomaticTypingAcquisition: true }
              : {},
        },
      });
    });
  } finally {
    clearTimeout(timer);
    signal?.removeEventListener("abort", abort);
    if (windows) child.kill("SIGKILL");
    else if (child.pid) {
      try {
        process.kill(-child.pid, "SIGKILL");
      } catch {
        /* already exited */
      }
    }
    await closed;
  }
}

function inside(base, path) {
  const rel = relative(base, path);
  return !isAbsolute(rel) && rel !== ".." && !rel.startsWith(".." + sep);
}

let lastSweep;
async function reapQueries(parent) {
  if (lastSweep?.parent === parent && Date.now() - lastSweep.time < 60_000) return;
  lastSweep = { parent, time: Date.now() };
  for (const entry of await readdir(parent, { withFileTypes: true })) {
    const match = /^query-(?:([1-9]\d*)-)?[a-zA-Z0-9_-]+$/.exec(entry.name);
    if (!entry.isDirectory() || !match) continue;
    const path = join(parent, entry.name);
    try {
      if (match[1]) {
        try {
          process.kill(Number(match[1]), 0);
          continue;
        } catch (error) {
          if (error.code !== "ESRCH") continue;
        }
      } else if (Date.now() - (await lstat(path)).mtimeMs < 3_600_000) continue;
      await rm(path, { recursive: true, force: true });
    } catch {
      // A concurrent sweep or a locked file must not block the query.
    }
  }
}

function locationKey(uri, position) {
  try {
    const path = resolve(fileURLToPath(uri));
    return JSON.stringify([windows ? path.toLowerCase() : path, position.line, position.character]);
  } catch {
    return undefined;
  }
}

async function enhance(page, sources, cwd, dataDir, signal, lookup) {
  const anchor = page.results.find((r) => r.kind === "definition") || page.results[0];
  if (!anchor || !dataDir || !sources.has(anchor.path)) return;
  const server = lookup(extname(anchor.path));
  if (!server) return;
  const workspace = await realpath(cwd);
  if (inside(workspace, dataDir) || inside(workspace, server.command[0])) return;
  let parent = await realpath(dataDir);
  for (const name of ["cache", "code-intel"]) {
    if (inside(workspace, parent)) return;
    const next = join(parent, name);
    await mkdir(next, { recursive: true });
    const resolved = await realpath(next);
    if (!inside(parent, resolved)) return;
    if (inside(workspace, resolved)) return;
    parent = resolved;
  }
  await reapQueries(parent);
  const dir = await mkdtemp(join(parent, "query-" + process.pid + "-"));
  try {
    for (const [file, text] of sources) {
      signal?.throwIfAborted();
      const target = join(dir, file);
      if (!inside(dir, target)) return;
      await mkdir(dirname(target), { recursive: true });
      await writeFile(target, text, { flag: "wx" });
    }
    function location(row) {
      const line = row.line - 1;
      const source = sources.get(row.path)?.split("\n")[line] || "";
      const character = [...source].slice(0, row.column - 1).join("").length;
      return { uri: pathToFileURL(join(dir, row.path)).href, position: { line, character } };
    }
    const { uri, position } = location(anchor);
    const matches = await references(
      server.command,
      dir,
      server.language,
      uri,
      sources.get(anchor.path),
      position,
      signal,
      server.timeout,
    );
    if (!Array.isArray(matches)) return;
    const ids = new Set(matches.map((m) => locationKey(m?.uri, m?.range?.start)).filter(Boolean));
    const confirmed = page.results.filter((row) => {
      const loc = location(row);
      return ids.has(locationKey(loc.uri, loc.position));
    });
    if (confirmed.length) {
      for (const row of confirmed) row.semantic = true;
      page.backend = "lsp+tree-sitter";
      page.anchor = anchor.path + ":" + anchor.line + ":" + anchor.column;
    }
  } finally {
    await rm(dir, { recursive: true, force: true, maxRetries: 3 });
  }
}

export function codeIntelExtension(dataDir, lookup = localServer) {
  return {
    name: "code-intel",
    hidden: true,
    replaceable: false,
    factory(pi) {
      const pagination = {
        offset: Type.Optional(Type.Integer({ minimum: 0, maximum: Number.MAX_SAFE_INTEGER })),
        maxBytes: Type.Optional(Type.Integer({ minimum: 512, maximum: 65536 })),
        limit: Type.Optional(Type.Integer({ minimum: 1, maximum: 200 })),
      };
      for (const outline of [true, false]) {
        pi.registerTool({
          name: outline ? "symbol_outline" : "find_references",
          label: outline ? "Symbol outline" : "Find references",
          description: outline
            ? "List source declarations, scopes and line ranges in a workspace file or directory."
            : "Find exact identifier definitions and uses in workspace code. Optional local LSP marks semantic matches.",
          parameters: Type.Object(
            outline
              ? { path: Type.String(), ...pagination }
              : {
                  symbol: Type.String({ minLength: 1 }),
                  path: Type.Optional(Type.String()),
                  useLsp: Type.Optional(Type.Boolean()),
                  ...pagination,
                },
          ),
          exposure: "direct",
          annotations: { readOnlyHint: true },
          async execute(_id, args, signal, _update, ctx) {
            if (!helper) throw new Error("Code intelligence helper is not installed");
            const request = {
              path: args.path,
              limit: args.limit,
              maxBytes: args.maxBytes,
              offset: args.offset,
              symbol: outline ? undefined : args.symbol,
              useLsp: !outline && !!args.useLsp && !!dataDir,
            };
            const runHelper = (input) => new Promise((resolve, reject) => {
              const child = execFile(
                helper,
                [],
                { cwd: ctx.cwd, signal, windowsHide: true, timeout: 15000, maxBuffer: 12 * 1024 * 1024 },
                (error, out) => {
                  if (error) return reject(error);
                  try {
                    resolve(JSON.parse(out));
                  } catch (e) {
                    reject(e);
                  }
                },
              );
              child.stdin.on("error", reject);
              child.stdin.end(JSON.stringify(input));
            });
            const page = await runHelper(request).catch((error) => {
              if (!request.useLsp || error.code !== "ERR_CHILD_PROCESS_STDIO_MAXBUFFER") throw error;
              signal?.throwIfAborted();
              return runHelper({ ...request, useLsp: false });
            });
            const { sources, ...result } = page;
            if (sources) {
              try {
                const enhanced = structuredClone(result);
                await enhance(enhanced, new Map(sources), ctx.cwd, dataDir, signal, lookup);
                // Keep the complete AST page if semantic annotations would overflow it.
                if (Buffer.byteLength(JSON.stringify(enhanced)) <= (args.maxBytes ?? 32768))
                  Object.assign(result, enhanced);
              } catch {
                signal?.throwIfAborted();
              }
            }
            return { content: [{ type: "text", text: JSON.stringify(result) }], details: result };
          },
        });
      }
    },
  };
}
