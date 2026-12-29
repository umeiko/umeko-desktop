// Bundle the formula service and the MathJax parts it uses into one file,
// runtime/math-service.mjs, so the package ships one file instead of the
// several thousand files of the MathJax packages.
import { build } from 'esbuild';
import { fileURLToPath } from 'node:url';

const here = (path) => fileURLToPath(new URL(path, import.meta.url));
await build({
  entryPoints: [here('./service.mjs')],
  outfile: process.argv[2] || here('../math-service.mjs'),
  bundle: true,
  platform: 'node',
  format: 'esm',
  target: 'node20',
  minify: true,
  legalComments: 'none',
  logLevel: 'warning',
});
