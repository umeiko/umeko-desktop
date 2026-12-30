// Bundle all public subpaths together so extensions and the SDK use the
// same registries and constructors, including through typebox/value.
import { build } from "esbuild";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { resolve } from "node:path";

if (process.argv[2] === "--release") {
  await bundleRelease(resolve(process.argv[3]));
} else {
  await bundleTypebox(process.argv[2]);
}

async function bundleTypebox(outdir) {
  const root = fileURLToPath(new URL("./node_modules/typebox/", import.meta.url));
  const manifest = JSON.parse(readFileSync(resolve(root, "package.json"), "utf8"));
  const entryPoints = Object.values(manifest.exports).map(entry => {
    if (entry.import !== entry.default || !entry.import?.startsWith("./build/"))
      throw new Error("Unexpected TypeBox exports");
    return resolve(root, entry.import);
  });
  await build({
    entryPoints, outbase: resolve(root, "build"), outdir,
    bundle: true, splitting: true, platform: "node", format: "esm", target: "node22",
    outExtension: { ".js": ".mjs" }, keepNames: true, minifyWhitespace: true,
  });
}

async function bundleRelease(release) {
  const options = {
    bundle: true, platform: "node", format: "esm", target: "node22",
    keepNames: true, minifyWhitespace: true, absWorkingDir: release,
  };
  // Like TypeBox, share one graph across both public schema entry points.
  const schema = "node_modules/@earendil-works/pi-schema/dist";
  await build({
    ...options, entryPoints: [schema + "/index.js", schema + "/formats/index.js"],
    outdir: schema, splitting: true, allowOverwrite: true, packages: "external",
  });

  // Match the desktop loadPackage contract. Leave the SDK facade and Pi
  // packages external so extensions see the same classes and registries.
  const src = resolve(release, "node_modules/@gotgenes/pi-subagents/src");
  await build({
    ...options, outfile: "subagents-bundled.mjs",
    footer: { js: 'export const subagentCompat = ' + JSON.stringify(process.argv[4]) + ';' },
    alias: {
      "#src/settings": fileURLToPath(new URL("./subagent-settings.mjs", import.meta.url)),
      "#src/config/default-agents": fileURLToPath(new URL("./subagent-defaults.mjs", import.meta.url)),
      "#src": src,
    },
    external: ["typebox", "@earendil-works/pi-ai", "@earendil-works/pi-tui"],
    plugins: [{ name: "desktop-sdk", setup(builder) {
      builder.onResolve({ filter: /^@earendil-works\/pi-coding-agent$/ },
        () => ({ path: "./subagent-sdk.mjs", external: true }));
    }}],
    stdin: { resolveDir: src, contents: `
      export { default as factory } from "./index.ts";
      export { getSubagentsService as getService } from "./service/service.ts";
      import { AskParentTool } from "./session/ask-parent-tool.ts";
      import { NotifyParentTool } from "./session/notify-parent-tool.ts";
      import { loadCustomAgents } from "./config/custom-agents.ts";
      import { AgentTypeRegistry } from "./config/agent-types.ts";
      import { expandMcpToolPatterns } from "./session/mcp-tool-patterns.ts";
      export function resumeTools(ask, notify = ask) {
        return [new AskParentTool(ask).toToolDefinition(), new NotifyParentTool(notify).toToolDefinition()];
      }
      export function availableMcpTools(type, cwd, candidates) {
        if (typeof type !== "string") return [];
        const registry = new AgentTypeRegistry(() => loadCustomAgents(cwd));
        if (!registry.isValidType(type)) return [];
        const declared = registry.getToolNamesForType(type);
        const allowed = new Set(expandMcpToolPatterns(declared, candidates).toolNames);
        return candidates.filter(name => allowed.has(name));
      }
    ` },
  });
}
