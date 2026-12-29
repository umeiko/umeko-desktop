import { execFile } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { mkdtemp, open, readFile, realpath, rm, stat } from 'node:fs/promises';
import { basename, join, normalize } from 'node:path';
import { promisify } from 'node:util';
import { Type } from 'typebox';

const exec = promisify(execFile);
const maxOcrPages = 6;
const maxImageBytes = 3 * 1024 * 1024;
const pageNumber = Type.Integer({minimum:1, maximum:100000});
const utf8 = new TextDecoder('utf-8', {fatal:true});
const windows1252 = new TextDecoder('windows-1252').decode(Uint8Array.from({length:256}, (_, index) => index));
const byteOf = new Map([...windows1252].map((char, index) => [char, index]));

async function withPdfWorker(options, cwd, source, mode, start, count, signal, consume) {
  const {referenceDir, pdfWorker, prepareLocalCommand} = options;
  if (normalize(referenceDir) !== await realpath(referenceDir)) throw new Error('The Study Buddy reference folder is unavailable.');
  const directory = await mkdtemp(join(referenceDir, '.pdf-work-'));
  try {
    const [file, ...prefix] = pdfWorker;
    const args = [...prefix, mode, source, directory, String(start), String(count)];
    const launch = await prepareLocalCommand?.({file,args,cwd}, signal) || {file,args};
    try {
      await exec(launch.file, launch.args, {cwd:launch.cwd || cwd, env:launch.env, windowsHide:true,
        signal, timeout:22000, maxBuffer:64 * 1024});
    } catch (error) {
      signal?.throwIfAborted();
      throw new Error(error.killed ? 'Local PDF processing timed out.' : 'The local PDF processor could not open this file.');
    }
    const result = JSON.parse(await readFile(join(directory, 'result.json'), 'utf8'));
    if (result.error) throw new Error(result.error);
    return await consume(result, directory);
  } finally {
    await rm(directory, {recursive:true, force:true}).catch(() => {});
  }
}

function recoverText(input) {
  // PDF extraction can return UTF-8 bytes misinterpreted as Windows-1252 or Latin-1.
  // Only replace byte sequences that decode to a real UTF-8 character.
  const glyphs = [...input];
  const byte = char => byteOf.get(char) ?? (char?.charCodeAt(0) <= 255 ? char.charCodeAt(0) : -1);
  let text = '', repaired = false;
  for (let index = 0; index < glyphs.length; index++) {
    const lead = byte(glyphs[index]);
    const size = lead >= 0xC2 && lead <= 0xDF ? 2 : lead >= 0xE0 && lead <= 0xEF ? 3 : lead >= 0xF0 && lead <= 0xF4 ? 4 : 0;
    if (size && index + size <= glyphs.length) {
      const tail = glyphs.slice(index + 1, index + size).map(byte);
      if (tail.every(value => value >= 0x80 && value <= 0xBF)) {
        try {
          text += utf8.decode(Uint8Array.of(lead, ...tail));
          index += size - 1;
          repaired = true;
          continue;
        } catch { /* Leave an ambiguous byte sequence untouched. */ }
      }
    }
    text += glyphs[index];
  }
  text = text.replace(/\r\n?|\f/g, '\n').normalize('NFC').trim();
  const damage = (text.match(/\ufffd|\p{Co}|[\u0000-\u0008\u000e-\u001f\u007f-\u009f]|\(cid:\d+\)/gu) || []).length;
  const status = !text || /^[\s\p{N}\p{P}]{1,8}$/u.test(text) ? 'missing' :
    damage && (damage >= 4 || damage / text.length > .025) ? 'garbled' : 'ok';
  return {text, status, repaired};
}

function alternatePages(text) {
  const sections = text.split(/^--- Page (\d+) ---[ \t]*$/gm);
  const pages = new Map();
  for (let index = 1; index < sections.length; index += 2) {
    const page = Number(sections[index]);
    if (!pages.has(page)) pages.set(page, recoverText(sections[index + 1]));
  }
  return {total:Number(sections[0].match(/^Pages: (\d+)/)?.[1]) || undefined, pages};
}

export async function readStudyPdfText(file, start, count, options, cwd, signal, nativeText) {
  let result, extractError;
  try {
    result = await withPdfWorker(options, cwd, file, 'text', start, count, signal, value => ({
      total:value.total, pages:new Map(value.pages.map(row => [row.page, recoverText(row.text)])),
    }));
  } catch (error) {
    signal?.throwIfAborted();
    extractError = error;
  }
  if (!result || [...result.pages.values()].some(page => page.status !== 'ok')) {
    try {
      const alternate = alternatePages(await nativeText());
      if (!result) result = alternate;
      else for (const [number, page] of result.pages) {
        const fallback = alternate.pages.get(number);
        if (page.status !== 'ok' && fallback?.status === 'ok') result.pages.set(number, fallback);
      }
    } catch (error) {
      signal?.throwIfAborted();
      if (!result) throw extractError || error;
    }
  }

  const missing = [], garbled = [], repaired = [], output = [];
  for (const [page, data] of result.pages) {
    if (data.status === 'missing') missing.push(page);
    if (data.status === 'garbled') garbled.push(page);
    if (data.repaired && data.status === 'ok') repaired.push(page);
    output.push(`--- Page ${page} ---\n${data.status === 'missing' ? '[No usable text layer.]' : data.text}`);
  }
  const hint = [...(repaired.length ? [`Pages with repaired character encoding: ${repaired.join(', ')}.`] : []),
    ...(missing.length ? [`Pages without usable text: ${missing.join(', ')}.`] : []),
    ...(garbled.length ? [`Pages with likely text-layer corruption: ${garbled.join(', ')}.`] : []),
    ...(!output.length || missing.length || garbled.length ? ['Use ocr_pdf for the affected pages if their content is needed.'] : [])];
  return [...(result.total ? [`Pages: ${result.total}`] : []), ...hint, ...output].join('\n\n').slice(0, 28000);
}

export function registerStudyPdfOcr(pi, options, sourcePdf) {
  if (!options.pdfWorker?.length || !options.referenceDir || !options.pdfVision) return;
  let running = false;
  pi.registerTool({name:'ocr_pdf', label:'PDF OCR', exposure:'direct',
    description:'Transcribe a scanned PDF or pages whose text extraction is garbled or empty. Provide 1-based inclusive start_page and end_page, at most 6 pages per call. If end_page is omitted, read up to 3 pages starting at start_page. Sends only the rendered pages to the current vision-capable chat model or the configured auxiliary vision model. Saves Markdown in this topic’s reference folder and returns the file path and page status, without transcript text.',
    promptGuidelines:['Use read_pdf_text first unless OCR is explicitly requested. Use ocr_pdf on relevant pages with an empty or unreadable text layer. For large scans, choose a small range and ask the user to narrow the range if needed. If no vision model is available, state that clearly and point to Settings → Multimodal → Auxiliary vision.'],
    parameters:Type.Object({path:Type.String({minLength:1,maxLength:4096}), start_page:Type.Optional(pageNumber), end_page:Type.Optional(pageNumber)}),
    async execute(_id, {path, start_page:start = 1, end_page:end}, signal, _update, ctx) {
      const count = end === undefined ? Math.min(3, 100001 - start) : end - start + 1;
      if (!Number.isInteger(count) || count < 1 || count > maxOcrPages)
        throw new Error('Choose an inclusive page range of 1–6 pages, such as start_page: 10, end_page: 12.');
      const target = options.pdfVision.target(ctx.model);
      if (!target) throw new Error('Cannot OCR this PDF without a vision model. Choose a vision-capable chat model or configure and enable Auxiliary vision in Settings → Multimodal.');
      if (running) throw new Error('This Study Buddy is already recognizing another PDF.');
      running = true;
      try {
        const file = await sourcePdf(path, ctx.cwd);
        const deadline = AbortSignal.timeout(105000);
        const workSignal = signal ? AbortSignal.any([signal, deadline]) : deadline;
        const rows = await withPdfWorker(options, ctx.cwd, file, 'image', start, count, workSignal, async (result, directory) => {
          if (end !== undefined && end > result.total)
            throw new Error(`The selected range ends at page ${end}, but the PDF has ${result.total} pages.`);
          const rows = [];
          for (const {page, rendered} of result.pages) {
            signal?.throwIfAborted();
            if (!rendered || deadline.aborted) { rows.push({page, error:'Page could not be rendered or the time limit was reached.'}); continue; }
            try {
              const imagePath = join(directory, `${page}.jpg`);
              if ((await stat(imagePath)).size > maxImageBytes) throw new Error('Rendered page exceeds the image size limit.');
              const data = (await readFile(imagePath)).toString('base64');
              const recognized = await options.pdfVision.transcribe(data, page, target,
                AbortSignal.any([workSignal, AbortSignal.timeout(28000)]));
              rows.push({page, text:recognized.text.trim(), truncated:recognized.truncated});
            } catch (error) {
              signal?.throwIfAborted();
              rows.push({page, error:deadline.aborted ? 'OCR time limit was reached.' : 'The vision model did not produce readable text for this page.'});
            }
          }
          return rows;
        });
        signal?.throwIfAborted();
        const completedPages = rows.filter(row => row.text).map(row => row.page);
        const failedPages = rows.filter(row => row.error).map(row => row.page);
        const truncatedPages = rows.filter(row => row.truncated).map(row => row.page);
        if (!completedPages.length) throw new Error(`OCR did not complete for pages ${failedPages.join(', ')}. Check the selected vision model or try a smaller page range.`);
        const last = rows.at(-1).page;
        const title = `${basename(file).slice(0, 85)} · OCR ${start}–${last}`;
        const stem = basename(file).replace(/\.pdf$/i, '').replace(/[<>:"/\\|?*\x00-\x1f]/g, '-').replace(/^\.+/, '').trim().slice(0, 60) || 'PDF';
        if (normalize(options.referenceDir) !== await realpath(options.referenceDir)) throw new Error('The Study Buddy reference folder moved.');
        const pathOut = join(options.referenceDir, `${stem}-OCR-${start}-${last}-${randomUUID().slice(0, 8)}.md`);
        const body = rows.map(row => `## Page ${row.page}\n\n${row.error ? `> ${row.error}` : row.text +
          (row.truncated ? '\n\n> OCR output was truncated for this page.' : '')}`).join('\n\n');
        const output = await open(pathOut, 'wx');
        try {
          await output.writeFile(`# ${title.replace(/[\r\n]/g, ' ')}\n\n${body}\n`, 'utf8');
          await output.close();
        } catch (error) {
          await output.close().catch(() => {});
          await rm(pathOut, {force:true}).catch(() => {});
          throw error;
        }
        return {content:[{type:'text', text:JSON.stringify({path:pathOut, title, completedPages, failedPages, truncatedPages,
          message:'OCR saved to the current topic’s reference folder. Read the file only if its contents are needed for the task.'})}]};
      } finally { running = false; }
    }});
}
