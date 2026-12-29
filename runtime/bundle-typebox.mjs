// Bundle all public subpaths together so extensions and the SDK use the
// same registries and constructors, including through typebox/value.
import { build } from "esbuild";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { resolve } from "node:path";

const root = fileURLToPath(new URL("./node_modules/typebox/", import.meta.url));
const manifest = JSON.parse(readFileSync(resolve(root, "package.json"), "utf8"));
const entryPoints = Object.values(manifest.exports).map(entry => {
  if (entry.import !== entry.default || !entry.import?.startsWith("./build/"))
    throw new Error("Unexpected TypeBox exports");
  return resolve(root, entry.import);
});
await build({
  entryPoints, outbase: resolve(root, "build"), outdir: process.argv[2],
  bundle: true, splitting: true, platform: "node", format: "esm", target: "node22",
  outExtension: { ".js": ".mjs" }, keepNames: true, minifyWhitespace: true,
});
