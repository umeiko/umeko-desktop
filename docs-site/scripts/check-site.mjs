import assert from 'node:assert/strict'
import { readdir, readFile, stat } from 'node:fs/promises'
import { dirname, join, relative, resolve, sep } from 'node:path'
import { fileURLToPath } from 'node:url'
import { createHash } from 'node:crypto'

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const dist = join(root, '.vitepress/dist')
const base = process.env.DOCS_BASE || '/umeko-desktop/'
const failures = []
const route = (dir, path) => relative(dir, path).split(sep).join('/')

async function walk(dir) {
  const entries = await readdir(dir, { withFileTypes: true })
  const children = await Promise.all(entries.map(async entry => {
    if (['node_modules', '.vitepress', 'public', 'scripts'].includes(entry.name)) return []
    const path = join(dir, entry.name)
    return entry.isDirectory() ? walk(path) : [path]
  }))
  return children.flat()
}

const sources = (await walk(root)).filter(path => path.endsWith('.md') && route(root, path) !== 'README.md')
const zh = sources.filter(path => !route(root, path).startsWith('en/')).map(path => route(root, path)).sort()
const en = sources.filter(path => route(root, path).startsWith('en/')).map(path => route(join(root, 'en'), path)).sort()
assert.deepEqual(zh, en, 'Chinese and English must have matching page paths')
assert.ok(zh.includes('index.md') && zh.includes('start/quick-start.md'))
const sharedScenes = new Set()
const sceneFiles = new Set()

// The companion demo is selected by Vue after hydration, outside the static link walk.
const demo = await readFile(join(dist, 'examples/yanami-live.webp'))
assert.equal(demo.toString('ascii', 8, 12), 'WEBP')
assert.ok(demo.includes('ANIM') && demo.includes('ANMF'), 'Expected an animated desktop pet preview')
const still = await readFile(join(dist, 'examples/yanami-still.png'))
assert.deepEqual([still.readUInt32BE(16), still.readUInt32BE(20)], [320, 320])

// First-run forms use a fresh profile and can be captured independently of the full desktop.
for (const prefix of ['capture', 'capture-setup']) {
  const captures = []
  let captureRevision
  for (const language of ['zh', 'en']) {
    const metadata = JSON.parse(await readFile(join(root, `public/images/${prefix}-${language}.json`), 'utf8'))
    assert.equal(metadata.language, language)
    assert.equal(metadata.theme, 'docs-white', 'Documentation screenshots use the pure-white app theme')
    assert.match(metadata.sourceCommit, /^[a-f0-9]{40}$/)
    captureRevision ??= metadata.sourceCommit
    assert.equal(metadata.sourceCommit, captureRevision, 'Use the same checkout for both capture sets')
    const names = []
    for (const entry of metadata.captures) {
      assert.ok(entry.file.endsWith(`-${language}.png`))
      const bytes = await readFile(join(root, 'public/images', entry.file))
      assert.equal(createHash('sha256').update(bytes).digest('hex'), entry.sha256, `Screenshot provenance mismatch: ${entry.file}`)
      assert.ok(!sceneFiles.has(entry.file), 'Duplicate capture: ' + entry.file)
      sceneFiles.add(entry.file)
      assert.deepEqual([bytes.readUInt32BE(16), bytes.readUInt32BE(20)], entry.viewport ?? metadata.viewport, entry.file)
      names.push(entry.file.replace(`-${language}.png`, ''))
    }
    captures.push(names.sort())
  }
  assert.deepEqual(captures[0], captures[1], 'Every captured scene needs separate Chinese and English UI')
}
for (const path of sources) {
  const otherLanguage = route(root, path).startsWith('en/') ? 'zh' : 'en'
  const markdown = await readFile(path, 'utf8')
  for (const [, alt, file] of markdown.matchAll(/!\[([^\]]*)\]\(\/images\/([\w-]+\.png)\)/g)) {
    assert.ok(alt.trim(), 'Missing screenshot description: ' + path)
    assert.ok(sceneFiles.has(file), 'Missing capture metadata: ' + file)
    sharedScenes.add(file)
  }
  assert.ok(!markdown.includes(`-${otherLanguage}.png`), `Wrong screenshot language: ${path}`)
}

assert.deepEqual(sharedScenes, sceneFiles, 'Every captured screen should illustrate a guide in both languages')
// README links use the published Pages URL even when testing another base.
for (const name of ['README.md', 'README.zh-CN.md']) {
  const readme = await readFile(join(root, '..', name), 'utf8')
  const language = name === 'README.md' ? 'en' : 'zh'
  for (const [, file] of readme.matchAll(/!\[[^\]]*\]\(docs-site\/public\/images\/([\w-]+\.png)\)/g)) {
    assert.ok(sceneFiles.has(file) && file.endsWith('-' + language + '.png'), name + ' references ' + file)
  }
  for (const [, path, anchor] of readme.matchAll(/https:\/\/umeiko\.github\.io\/umeko-desktop\/([\w./-]*)(?:#([\w-]+))?/g)) {
    const target = join(dist, path.endsWith('/') || !path ? path + 'index.html' : path)
    const page = await readFile(target, 'utf8')
    if (anchor) assert.ok(page.includes('id="' + anchor + '"'), name + ' links to missing #' + anchor)
  }
}

const cache = new Map()
async function html(path) {
  if (!cache.has(path)) cache.set(path, await readFile(path, 'utf8'))
  return cache.get(path)
}
function decode(value) {
  return value.replace(/&amp;/g, '&').replace(/&#39;/g, "'").replace(/&quot;/g, '"')
}

for (const page of zh) {
  const output = page.replace(/\.md$/, '.html')
  const headings = document => [...document.matchAll(/<h[1-6] id="([^"]+)"/g)].map(match => match[1])
  assert.deepEqual(
    headings(await html(join(dist, output))),
    headings(await html(join(dist, 'en', output))),
    `Translated headings must share stable anchors for language switching: ${page}`
  )
}

let links = 0
for (const source of sources) {
  const page = route(root, source).replace(/\.md$/, '.html')
  const output = join(dist, page)
  const document = await html(output)
  const lang = page.startsWith('en/') ? 'en' : 'zh-Hans'
  assert.ok(document.includes(`lang="${lang}"`), `Wrong document language: ${page}`)
  for (const [tag] of document.matchAll(/<(?:a|link|script|img)\b[^>]*>/gi)) {
    for (const [, , raw] of tag.matchAll(/\b(href|src)="([^"]*)"/gi)) {
      const value = decode(raw)
      if (!value || /^(?:https?:|mailto:|tel:|data:|javascript:|\/\/)/i.test(value)) continue
      const url = new URL(value, `https://docs.invalid${base}${page}`)
      if (!url.pathname.startsWith(base)) {
        failures.push(`${page}: URL escapes deployment base: ${value}`)
        continue
      }
      let localPath = decodeURIComponent(url.pathname.slice(base.length))
      if (localPath.endsWith('/') || !localPath) localPath += 'index.html'
      const target = resolve(dist, localPath)
      if (!target.startsWith(dist + sep)) {
        failures.push(`${page}: URL escapes build directory: ${value}`)
        continue
      }
      links++
      try {
        assert.ok((await stat(target)).isFile())
        if (url.hash && target.endsWith('.html')) {
          const id = decodeURIComponent(url.hash.slice(1))
          if (!(await html(target)).includes(`id="${id}"`)) failures.push(`${page}: missing anchor: ${value}`)
        }
      } catch {
        failures.push(`${page}: missing local target: ${value}`)
      }
    }
  }
}

if (failures.length) {
  console.error(failures.join('\n'))
  process.exitCode = 1
} else {
  console.log(`Docs verified: ${sources.length} pages, ${zh.length} translation pairs, ${links} local links/assets/anchors.`)
}
