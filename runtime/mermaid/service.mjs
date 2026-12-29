// One isolated, time-limited layout per process. Never evaluate diagram text.
import { readFileSync } from 'node:fs'
import { DEFAULTS, parseMermaid, renderMermaidSVG } from '../node_modules/beautiful-mermaid/src/index.ts'
import { convertToElkFormat, elkToPositioned } from '../node_modules/beautiful-mermaid/src/layout-engine.ts'
import { elkLayoutSync } from '../node_modules/beautiful-mermaid/src/elk-instance.ts'
import { renderSvg } from '../node_modules/beautiful-mermaid/src/renderer.ts'

const options = { transparent: true, interactive: false, padding: 18, nodeSpacing: 40, layerSpacing: 42 }

function sizeCards(group, graph, labels, spacious) {
  // Budget for the visible cards, labels and short arrow stems *before* routing.
  Object.assign(group.layoutOptions, {
    'elk.layered.nodePlacement.bk.fixedAlignment': spacious ? 'BALANCED' : 'LEFTUP',
    'elk.layered.spacing.edgeNodeBetweenLayers': spacious ? '32' : '20',
    'elk.spacing.edgeNode': '18',
    'elk.spacing.nodeSelfLoop': '22',
    'elk.layered.spacing.edgeEdgeBetweenLayers': '16',
    'elk.layered.mergeEdges': 'false'
  })
  for (const child of group.children ?? []) {
    if (child.children) sizeCards(child, graph, labels, spacious)
    else if (['rectangle', 'rounded'].includes(graph.nodes.get(child.id)?.shape)) {
      child.width += 24
      child.height += 20
    }
  }
  for (const edge of group.edges ?? []) {
    for (const label of edge.labels ?? []) {
      label.width += 12
      label.height += 10
      labels.set(label.text, {width: label.width, height: label.height})
    }
  }
}

// ELK reserves space for labels, but the library also aligns nodes after routing.
// Verify the final coordinates, including the straight run before each arrow.
function clearLayout({nodes, edges}, labels) {
  const boxes = [...nodes]
  for (const edge of edges) {
    if (!edge.label) continue
    const size = labels.get(edge.label)
    if (!size || !edge.labelPosition) return false
    const {width, height} = size
    boxes.push({edge, width, height, x: edge.labelPosition.x - width / 2, y: edge.labelPosition.y - height / 2})
  }
  for (let i = 0; i < boxes.length; ++i) {
    const a = boxes[i]
    for (let j = 0; j < i; ++j) {
      const b = boxes[j]
      if (a.x < b.x + b.width && a.x + a.width > b.x &&
          a.y < b.y + b.height && a.y + a.height > b.y) return false
    }
  }
  for (const edge of edges) {
    const p = edge.points
    if (p.length < 2) return false
    for (let i = 1; i < p.length; ++i) {
      const a = p[i - 1], b = p[i]
      if ((i === 1 && edge.hasArrowStart || i === p.length - 1 && edge.hasArrowEnd)
          && Math.hypot(a.x - b.x, a.y - b.y) < 12) return false
      for (const box of boxes) {
        if (box.edge === edge || box.id === edge.source || box.id === edge.target) continue
        if (Math.min(a.x, b.x) < box.x + box.width && Math.max(a.x, b.x) > box.x &&
            Math.min(a.y, b.y) < box.y + box.height && Math.max(a.y, b.y) > box.y) return false
      }
    }
  }
  return true
}

function layout(graph) {
  for (const spacious of [false, true]) {
    const elk = convertToElkFormat(graph, spacious ? {...options, nodeSpacing: 64, layerSpacing: 76} : options)
    const labels = new Map()
    sizeCards(elk, graph, labels, spacious)
    const result = elkToPositioned(elkLayoutSync(elk), graph, false)
    if (result.edges.length === graph.edges.length && clearLayout(result, labels)) return result
  }
  throw new Error('Ambiguous layout')
}

function flowchart(source) {
  // Normalize compact links and semicolons without rewriting labels.
  let links = 0
  const lines = source.replace(/"[^"\n]*"|\[[^\]\n]*\]|\{[^}\n]*\}|\([^)\n]*\)|\|[^|\n]*\||%%[^\n]*|;|--(?=[ \t])|<?(?:-->|---|-\.->|-\.-|==>|===)(?:[ \t]+(?=\|))?/g,
    token => {
      if (token === ';') return '\n'
      if (token === '--') return ' --'
      if (!/^<?[-=]/.test(token)) return token
      ++links
      return ' ' + token.trim()
    })
  const graph = parseMermaid(lines)
  if (!graph.nodes.size || graph.nodes.size > 250 || graph.edges.length > 500)
    throw new Error('Invalid diagram size')
  if (graph.edges.length < links || /(?:-->|-\.->|==>|---)\s*$/m.test(lines) ||
      /[\[{][^}\]\n]*$/m.test(lines) || /^\s*click\s/im.test(lines))
    throw new Error('Incomplete diagram')
  const decisions = new Set()
  for (const node of graph.nodes.values()) {
    if (node.shape === 'diamond') {
      node.shape = 'rectangle'
      decisions.add(node.id)
    }
  }
  const svg = renderSvg(layout(graph), DEFAULTS, 'Inter', true)
  return svg.replace(/<g class="node" data-id="([\w-]+)"/g,
    (tag, id) => decisions.has(id) ? tag + ' data-decision="true"' : tag)
}

try {
  const source = readFileSync(0, 'utf8').trim()
  if (!source || source.length > 24000 || source.split('\n').length > 512)
    throw new Error('Diagram exceeds preview limits')
  const svg = /^(?:%%[^\n]*\n\s*)*(?:graph|flowchart)\s/i.test(source)
    ? flowchart(source) : renderMermaidSVG(source, options)
  if (svg.length > 1024 * 1024) throw new Error('Diagram too large')
  process.stdout.write(svg)
} catch {
  process.exitCode = 1
}
