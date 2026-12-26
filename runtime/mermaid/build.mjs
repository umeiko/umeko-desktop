import { build } from 'esbuild'
import { readFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'

// The desktop bundle doesn't ship the development node_modules tree.
const here = path => fileURLToPath(new URL(path, import.meta.url))
await build({
  entryPoints: [here('./service.mjs')],
  outfile: here('../mermaid-service.cjs'),
  platform: 'node',
  target: 'node22',
  format: 'cjs',
  bundle: true,
  plugins: [{
    name: 'unbundled-edge-layout',
    setup(builder) {
      // The pinned package exposes conversion *to* ELK, but its public layout
      // always merges incoming paths. Expose the inverse without forking it.
      builder.onLoad({ filter: /beautiful-mermaid[\\/]src[\\/]layout-engine\.ts$/ }, async ({path}) => ({
        loader: 'ts',
        contents: await readFile(path, 'utf8') + '\nexport { elkToPositioned }\n'
      }))
    }
  }],
  minify: true,
  legalComments: 'inline'
})
