// The bundled formula service: one JSON request per line in, one reply per line out.
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { existsSync } from 'node:fs';
import readline from 'node:readline';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

const service = fileURLToPath(new URL('../runtime/math-service.mjs', import.meta.url));

function start() {
  const child = spawn(process.execPath, ['--max-old-space-size=256', service], { stdio: ['pipe', 'pipe', 'inherit'] });
  const lines = readline.createInterface({ input: child.stdout });
  const waiting = new Map();
  let ready;
  const started = new Promise((resolve) => { ready = resolve; });
  lines.on('line', (line) => {
    const reply = JSON.parse(line);
    if (reply.ready) ready();
    else waiting.get(reply.id)?.(reply);
  });
  let id = 0;
  return {
    started,
    ask(request) {
      id += 1;
      const current = id;
      return new Promise((resolve) => {
        waiting.set(current, resolve);
        child.stdin.write(JSON.stringify({ id: current, em: 17, ex: 9, width: 600, ...request }) + '\n');
      });
    },
    stop() { child.stdin.end(); },
  };
}

test('formula service renders TeX as SVG that QtSvg can read', { skip: !existsSync(service) && 'run prepare_runtime.py first' }, async () => {
  const math = start();
  await math.started;
  try {
    const inline = await math.ask({ tex: 'y_1 = \\frac{a}{b}', display: false });
    assert.equal(inline.error, undefined);
    assert.match(inline.svg, /^<svg [^>]*width="[\d.]+px" height="[\d.]+px"/);
    assert.ok(inline.width > 20 && inline.height > 15 && inline.depth > 0);
    assert.doesNotMatch(inline.svg, / data-[a-z-]+=/);

    // Inline formulas are never split into several pictures.
    const long = await math.ask({ tex: 'a + b + c + d + e + f + g + h + i + j + k + l + m + n + o + p + q + r + s + t', display: false, width: 50 });
    assert.equal(long.error, undefined);

    // Stretched delimiters use nested <svg>, which QtSvg skips: they are flattened.
    const cases = await math.ask({ tex: 'f(x)=\\begin{cases} 1 & x<0 \\\\ \\text{其他} & x \\ge 0 \\end{cases}', display: true, family: 'Microsoft YaHei UI' });
    assert.equal(cases.error, undefined);
    assert.equal((cases.svg.match(/<svg\b/g) || []).length, 1);
    assert.match(cases.svg, /font-family="Microsoft YaHei UI"/);

    // \tag labels follow their formula instead of a browser-only full-width layout.
    const tagged = await math.ask({ tex: 'a_1 + 3d = 5. \\tag{1}', display: true });
    assert.equal(tagged.error, undefined);
    assert.match(tagged.svg, /width="[\d.]+px"/);

    // Table rules get an explicit stroke: QtSvg has no MathJax stylesheet.
    const array = await math.ask({ tex: '\\begin{array}{c|c} a & b \\\\ \\hline c & d \\end{array}', display: true });
    assert.match(array.svg, /stroke-width="70"/);

    const broken = await math.ask({ tex: 'x^{', display: false });
    assert.ok(broken.error);
  } finally {
    math.stop();
  }
});
