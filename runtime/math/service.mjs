// Resident TeX -> SVG service. One JSON request per stdin line, one JSON reply per stdout line.
// Request:  {"id": 1, "tex": "x^2", "display": false, "em": 16, "ex": 7.5, "width": 800}
// Reply:    {"id": 1, "svg": "<svg ...>", "width": 23.1, "height": 17.2, "depth": 4.1}  (pixels)
//           {"id": 1, "error": "message"}
import readline from 'node:readline';
import { mathjax } from '@mathjax/src/js/mathjax.js';
import { TeX } from '@mathjax/src/js/input/tex.js';
import { SVG } from '@mathjax/src/js/output/svg.js';
import { liteAdaptor } from '@mathjax/src/js/adaptors/liteAdaptor.js';
import { RegisterHTMLHandler } from '@mathjax/src/js/handlers/html.js';
import '@mathjax/src/js/input/tex/base/BaseConfiguration.js';
import '@mathjax/src/js/input/tex/ams/AmsConfiguration.js';
import '@mathjax/src/js/input/tex/newcommand/NewcommandConfiguration.js';
import '@mathjax/src/js/input/tex/noundefined/NoUndefinedConfiguration.js';
import '@mathjax/src/js/input/tex/boldsymbol/BoldsymbolConfiguration.js';
import '@mathjax/src/js/input/tex/braket/BraketConfiguration.js';
import '@mathjax/src/js/input/tex/cancel/CancelConfiguration.js';
import '@mathjax/src/js/input/tex/color/ColorConfiguration.js';
import '@mathjax/src/js/input/tex/mathtools/MathtoolsConfiguration.js';
import '@mathjax/src/js/input/tex/textmacros/TextMacrosConfiguration.js';
import '@mathjax/src/js/input/tex/unicode/UnicodeConfiguration.js';
import '@mathjax/src/js/input/tex/upgreek/UpgreekConfiguration.js';
import '@mathjax/src/js/input/tex/gensymb/GensymbConfiguration.js';
import '@mathjax/src/js/input/tex/cases/CasesConfiguration.js';
import '@mathjax/src/js/input/tex/enclose/EncloseConfiguration.js';
import '@mathjax/src/js/input/tex/extpfeil/ExtpfeilConfiguration.js';
import '@mathjax/src/js/input/tex/centernot/CenternotConfiguration.js';
import '@mathjax/src/js/input/tex/bbox/BboxConfiguration.js';
import '@mathjax/src/js/input/tex/textcomp/TextcompConfiguration.js';
import { MathJaxNewcmFont } from '@mathjax/mathjax-newcm-font/js/svg.js';
import './fonts.mjs';

// All dynamic font files are already imported above; their setup runs when MathJax asks for them.
mathjax.asyncLoad = () => ({});

const PACKAGES = ['base', 'ams', 'newcommand', 'noundefined', 'boldsymbol', 'braket', 'cancel', 'color',
  'mathtools', 'textmacros', 'unicode', 'upgreek', 'gensymb', 'cases', 'enclose', 'extpfeil', 'centernot',
  'bbox', 'textcomp'];

const adaptor = liteAdaptor({ fontSize: 16, cjkCharWidth: 1, unknownCharWidth: 0.6 });
RegisterHTMLHandler(adaptor);
const tex = new TeX({ packages: PACKAGES, formatError: (_jax, err) => { throw err; } });
// One SVG per formula: no automatic inline line breaking (Qt wraps around the image instead).
const svg = new SVG({ fontData: MathJaxNewcmFont, fontCache: process.env.MATH_FONT_CACHE || 'local',
  linebreaks: { inline: false } });
const doc = mathjax.document('', { InputJax: tex, OutputJax: svg });

const X_HEIGHT = MathJaxNewcmFont.defaultParams.x_height;
const escapeAttr = (text) => String(text).replace(/[&<>"]/g, (c) => `&#${c.charCodeAt(0)};`);
const EX = /^(-?[\d.]+)ex$/;
const exValue = (text) => { const m = EX.exec(text || ''); return m ? Number(m[1]) : NaN; };

// QtSvg (SVG Tiny 1.2) skips nested <svg> elements, which MathJax uses to clip the extender
// pieces of stretched delimiters (big braces of cases, tall brackets). Turn each one into a
// clipped, transformed group with the same geometry.
const NESTED = /<svg ([^>]*)>((?:(?!<svg)[\s\S])*?)<\/svg>/g;
const ATTR = /([a-zA-Z:]+)="([^"]*)"/g;
let clipCounter = 0;
function flattenNested(markup) {
  const open = markup.indexOf('>') + 1;
  const close = markup.lastIndexOf('</svg>');
  const clips = [];
  const body = markup.slice(open, close).replace(NESTED, (_all, attrs, inner) => {
    const a = {};
    for (const m of attrs.matchAll(ATTR)) a[m[1]] = m[2];
    const x = Number(a.x || 0), y = Number(a.y || 0), w = Number(a.width), h = Number(a.height);
    const [vx, vy, vw, vh] = (a.viewBox || `0 0 ${w} ${h}`).split(/\s+/).map(Number);
    const id = `mjx-clip-${++clipCounter}`;
    clips.push(`<clipPath id="${id}" clipPathUnits="userSpaceOnUse"><rect x="${x}" y="${y}" width="${w}" height="${h}"/></clipPath>`);
    const sx = w / vw, sy = h / vh;
    return `<g clip-path="url(#${id})"><g transform="translate(${x},${y}) scale(${sx},${sy}) translate(${-vx},${-vy})">${inner}</g></g>`;
  });
  if (!clips.length) return markup;
  return markup.slice(0, open) + `<defs>${clips.join('')}</defs>` + body + markup.slice(close);
}

// Table rules and frames get their stroke from MathJax's stylesheet in a browser; QtSvg has
// no stylesheet, so write the same values (mtable.js styles) onto the elements.
const TABLE_LINE = /<(line|rect)\b([^>]*?) data-(?:line|frame)="[^"]*"/g;
function inlineTableStyles(markup) {
  return markup.replace(TABLE_LINE, (all, tag, attrs) => {
    let extra = ' stroke-width="70" fill="none"';
    if (/class="mjx-dashed"/.test(attrs)) extra += ' stroke-dasharray="140"';
    if (/class="mjx-dotted"/.test(attrs)) extra += ' stroke-linecap="round" stroke-dasharray="0,140"';
    return `<${tag}${extra}${attrs}`;
  });
}

// MathJax places \tag labels at the right edge of a width:100% container, a layout
// that only a browser can resolve. A chat image has no container edge, so the label
// follows its line after a gap instead: "\tag{1}" -> "(1)", "\tag*{A}" -> "A".
const TAG = /\\tag(\*?)\s*\{((?:[^{}]|\{[^{}]*\})*)\}/g;
function withTagLabels(tex) {
  return tex.replace(TAG, (_all, star, label) => (star ? `\\qquad\\text{${label}}` : `\\qquad(\\text{${label}})`));
}

async function convert(req) {
  const em = Number(req.em) || 16;
  const ex = Number(req.ex) || em / 2;
  // Characters missing from the math font (e.g. Chinese in \text{}) are drawn as <text> and
  // their width is estimated by the adaptor in math-font em. The math is scaled so its x-height
  // matches the surrounding text, so one text em is 1/scale math em.
  const scale = Math.max(0.5, (ex / em) / X_HEIGHT);
  adaptor.options.cjkCharWidth = 1 / scale;
  adaptor.options.unknownCharWidth = 0.6 / scale;
  const node = await doc.convertPromise(withTagLabels(String(req.tex)), {
    display: Boolean(req.display), em, ex, containerWidth: Number(req.width) || 80 * em,
  });
  const parts = adaptor.childNodes(node);
  if (parts.length !== 1) throw new Error(`expected one svg, got ${parts.length}`);
  const root = parts[0];
  // Width/height come in ex; some layouts (e.g. tagged or full-width displays) give
  // a percentage instead, so fall back to the viewBox (1/1000 em of the math font).
  const box = String(adaptor.getAttribute(root, 'viewBox') || '').split(/\s+/).map(Number);
  let w = exValue(adaptor.getAttribute(root, 'width'));
  let h = exValue(adaptor.getAttribute(root, 'height'));
  if (!Number.isFinite(w)) w = box[2] / 1000 / X_HEIGHT;
  if (!Number.isFinite(h)) h = box[3] / 1000 / X_HEIGHT;
  if (!Number.isFinite(w) || !Number.isFinite(h)) throw new Error('formula has no size');
  const style = adaptor.getAttribute(root, 'style') || '';
  const valign = /vertical-align:\s*(-?[\d.]+)ex/.exec(style);
  const depth = valign ? -Number(valign[1]) * ex : 0;
  // Pixel sizes: browsers resolve these ex units against the surrounding text's x-height, so do the same.
  const width = w * ex;
  const height = h * ex;
  adaptor.setAttribute(root, 'width', `${width.toFixed(3)}px`);
  adaptor.setAttribute(root, 'height', `${height.toFixed(3)}px`);
  adaptor.removeAttribute(root, 'style');
  // data-* attributes are only for browsers; the lite serializer leaves "<" unescaped in them
  // (e.g. data-latex="x<0"), which makes the SVG invalid XML for QtSvg.
  let markup = flattenNested(inlineTableStyles(adaptor.outerHTML(root)).replace(/ data-[a-z-]+="[^"]*"/g, ''));
  if (req.family) markup = markup.replace(/font-family="serif"/g, `font-family="${escapeAttr(req.family)}"`);
  return { svg: markup, width, height, depth };
}

let queue = Promise.resolve();
const rl = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });
rl.on('line', (line) => {
  if (!line.trim()) return;
  let req;
  try { req = JSON.parse(line); } catch { return; }
  queue = queue.then(async () => {
    const started = process.hrtime.bigint();
    let reply;
    try {
      reply = { id: req.id, ...(await convert(req)) };
    } catch (err) {
      reply = { id: req.id, error: String(err && err.message || err) };
    }
    reply.ms = Number(process.hrtime.bigint() - started) / 1e6;
    process.stdout.write(JSON.stringify(reply) + '\n');
  });
});
rl.on('close', () => { queue.then(() => process.exit(0)); });
process.stdout.write(JSON.stringify({ ready: true }) + '\n');
