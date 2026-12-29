import assert from 'node:assert/strict';
import { mkdtemp, readFile, readdir, realpath, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';
import { createAuxiliaryVision } from '../runtime/auxiliary-vision.mjs';
import { readStudyPdfText, registerStudyPdfOcr } from '../runtime/study-pdf.mjs';

async function fixture(t) {
  const referenceDir = await realpath(await mkdtemp(join(tmpdir(), 'study-pdf-')));
  t.after(() => rm(referenceDir, {recursive:true, force:true}));
  const source = join(referenceDir, 'test.pdf');
  await writeFile(source, '%PDF-1.7');
  const requests = [];
  const config = {
    gateway:'http://127.0.0.1:1/', token:'test',
    models:[{id:'current-vision', providerID:'current-provider', input:['text','image']}, {id:'chat', input:['text']}],
    auxiliaryVision:{model:'helper', providerId:'other-provider', autoAnalyze:false, toolEnabled:true},
  };
  const {pdfVision} = createAuxiliaryVision({getConfig:() => config, fetchImpl:async (_url, request) => {
    requests.push(JSON.parse(request.body));
    return new Response('data: {"choices":[{"delta":{"content":"OCR body only"}}]}\n\ndata: [DONE]\n\n');
  }});
  const worker = `
    const fs = require('node:fs');
    const {join} = require('node:path');
    const [mode, source, folder, start, count] = process.argv.slice(1);
    const pages = Array.from({length:Math.min(+count, 5 - +start)}, (_, index) => ({page:+start + index}));
    for (const row of pages) {
      if (mode === 'image') {
        fs.writeFileSync(join(folder, row.page + '.jpg'), 'fixture JPEG bytes');
        row.rendered = true;
      } else row.text = ['cafÃ©', '', '\\uFFFD\\uFFFD\\uFFFD\\uFFFD', 'ordinary text'][row.page - 1];
    }
    fs.writeFileSync(join(folder, 'result.json'), JSON.stringify({total:4,pages}));
  `;
  const options = {referenceDir, pdfVision, pdfWorker:[process.execPath, '-e', worker, '--']};
  let tool;
  registerStudyPdfOcr({registerTool: value => tool = value}, options, async () => source);
  return {referenceDir, source, options, requests, config, tool};
}

test('PDF extraction repairs UTF-8 mojibake, tries another text engine and marks pages needing OCR', async t => {
  const {source, referenceDir, options} = await fixture(t);
  const result = await readStudyPdfText(source, 1, 4, options, referenceDir, undefined,
    async () => '--- Page 3 ---\nA legible alternate text layer.');
  assert.match(result, /Pages: 4/);
  assert.match(result, /Page 1 ---\ncafé/);
  assert.match(result, /Pages without usable text: 2/);
  assert.match(result, /Use ocr_pdf for the affected pages/);
  assert.match(result, /Page 3 ---\nA legible alternate text layer/);
  assert.match(result, /Page 4 ---\nordinary text/);
});

test('PDF OCR prefers native vision and returns only a saved reference and page metadata', async t => {
  const {referenceDir, source, requests, tool} = await fixture(t);
  const result = await tool.execute('call', {path:source,start_page:2,end_page:3}, undefined, undefined,
    {cwd:referenceDir,model:{id:'current-vision'}});
  const payload = JSON.parse(result.content[0].text);
  assert.deepEqual(payload.completedPages, [2,3]);
  assert.deepEqual(payload.failedPages, []);
  assert.doesNotMatch(result.content[0].text, /OCR body only|data:image/);
  assert.match(await readFile(payload.path, 'utf8'), /## Page 2\n\nOCR body only[\s\S]*## Page 3\n\nOCR body only/);
  assert.equal(requests.length, 2);
  for (const request of requests) {
    assert.equal(request.model, 'current-vision');
    assert.equal(request._umeko_provider, 'current-provider');
    assert.equal(request.messages.length, 2);
    assert.match(request.messages[1].content.find(block => block.type === 'image_url').image_url.url, /^data:image\/jpeg;base64,/);
    assert.equal(request.tools, undefined);
  }
  assert.ok(!(await readdir(referenceDir)).some(name => name.startsWith('.pdf-work-')));
});

test('PDF OCR falls back to the enabled auxiliary model and enforces range and configuration', async t => {
  const {referenceDir, requests, config, tool} = await fixture(t);
  const execute = args => tool.execute('call', {path:'test.pdf', ...args}, undefined, undefined, {cwd:referenceDir,model:{id:'chat'}});
  await assert.rejects(execute({start_page:1, end_page:7}), /1–6 pages/);
  await assert.rejects(execute({start_page:4, end_page:5}), /has 4 pages/);
  assert.equal(requests.length, 0);
  await execute({start_page:4});
  assert.equal(requests[0].model, 'helper');
  assert.equal(requests[0]._umeko_provider, 'other-provider');
  config.auxiliaryVision.toolEnabled = false;
  await assert.rejects(execute({}), /Settings → Multimodal/);
  config.auxiliaryVision = {};
  await assert.rejects(execute({}), /Cannot OCR/);
  assert.equal(requests.length, 1);
});

test('PDF OCR preserves completed pages when another page fails and honours cancellation', async t => {
  const {referenceDir, requests, options, tool} = await fixture(t);
  const transcribe = options.pdfVision.transcribe;
  options.pdfVision.transcribe = (image, page, target, signal) => {
    if (page === 2) throw new Error('Test vision timeout');
    return transcribe(image, page, target, signal);
  };
  const ctx = {cwd:referenceDir,model:{id:'chat'}};
  const done = await tool.execute('partial', {path:'test.pdf',start_page:1,end_page:2}, undefined, undefined, ctx);
  const result = JSON.parse(done.content[0].text);
  assert.deepEqual(result.completedPages, [1]);
  assert.deepEqual(result.failedPages, [2]);
  assert.match(await readFile(result.path, 'utf8'), /Page 2[\s\S]*did not produce readable text/);
  const stopped = new AbortController();
  stopped.abort();
  await assert.rejects(tool.execute('cancelled', {path:'test.pdf'}, stopped.signal, undefined, ctx), /abort/i);
  assert.equal(requests.length, 1);
  assert.ok(!(await readdir(referenceDir)).some(name => name.startsWith('.pdf-work-')));
});
