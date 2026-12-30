import {constants} from 'node:fs';
import {access, mkdir, readFile, writeFile} from 'node:fs/promises';
import {diffChars} from 'diff';
import {decodeEditableText} from './editable-text.mjs';

const pi = import.meta.resolve('@earendil-works/pi-coding-agent');
const {createEditToolDefinition: createBaseEdit} = await import(new URL('./core/tools/edit.js', pi));
const {createWriteToolDefinition} = await import(new URL('./core/tools/write.js', pi));
const {normalizeToLF, normalizeForFuzzyMatch, applyReplacementsToOriginal, generateEditDiff} =
  await import(new URL('./core/tools/edit-diff.js', pi));
const {resolveToCwd} = await import(new URL('./core/tools/path-utils.js', pi));
const {withFileMutationQueue} = await import(new URL('./core/tools/file-mutation-queue.js', pi));

const defaultOperations = {
  access: file => access(file, constants.R_OK | constants.W_OK),
  readFile,
  writeFile,
};
const indentation = line => /^[ \t]*/u.exec(line)[0];
const segmenter = new Intl.Segmenter();

function occurrences(text, search) {
  const result = [];
  for (let index = text.indexOf(search); index !== -1; index = text.indexOf(search, index + search.length)) {
    result.push(index);
  }
  return result;
}

function indexedLines(text) {
  let offset = 0;
  return text.split('\n').map(line => {
    const entry = {line, offset};
    offset += line.length + 1;
    return entry;
  });
}

function lineIndex(lines, offset) {
  let first = 0;
  let end = lines.length;
  while (first + 1 < end) {
    const middle = Math.floor((first + end) / 2);
    if (lines[middle].offset > offset) end = middle;
    else first = middle;
  }
  return first;
}

function originalOffset(lines, foldedLines, offset) {
  const index = lineIndex(foldedLines, offset);
  const target = offset - foldedLines[index].offset;
  const original = lines[index];
  const trimmed = original.line.trimEnd();
  if (target === 0) return original.offset;
  if (target === foldedLines[index].line.length) return original.offset + trimmed.length;
  if (trimmed === foldedLines[index].line) return original.offset + target;

  // Only edit at character boundaries, even if NFKC changes the number of
  // code units. Match against the same normalized text Pi displays.
  let consumed = 0;
  let position;
  let normalized = '';
  for (const {segment, index: start} of segmenter.segment(trimmed)) {
    const folded = normalizeForFuzzyMatch('x' + segment + 'x').slice(1, -1);
    normalized += folded;
    consumed += folded.length;
    if (consumed === target) position = original.offset + start + segment.length;
  }
  return normalized === foldedLines[index].line ? position : undefined;
}

function reindent(oldLines, actualLines, replacement) {
  const oldIndents = oldLines.filter(line => line.trim()).map(indentation);
  const actualIndents = actualLines.filter(line => line.trim()).map(indentation);
  const base = oldIndents.reduce((a, b) => a.length <= b.length ? a : b);
  const depths = new Map();
  for (const [i, value] of oldIndents.entries()) {
    const actual = actualIndents[i];
    const relative = value.slice(base.length);
    if (!value.startsWith(base) || (depths.has(relative) && depths.get(relative) !== actual)) return;
    depths.set(relative, actual);
  }
  const ordered = [...depths.keys()].sort((a, b) => b.length - a.length);
  for (const child of ordered) {
    const parent = ordered.find(depth => child !== depth && child.startsWith(depth));
    if (parent !== undefined && (!depths.get(child).startsWith(depths.get(parent)) ||
        depths.get(child) === depths.get(parent))) return;
  }
  const newLines = replacement.split('\n');
  const newIndents = newLines.filter(line => line.trim()).map(indentation);
  if (!newIndents.length) return replacement;
  const newBase = newIndents.reduce((a, b) => a.length <= b.length ? a : b);
  const originalBase = depths.get('');
  const stableStyle = base.includes('\t') === originalBase.includes('\t') &&
    [...depths].every(([relative, actual]) => actual === originalBase + relative);
  for (const [i, line] of newLines.entries()) {
    if (!line.trim()) continue;
    const indent = indentation(line);
    if (!indent.startsWith(newBase)) return;
    const relative = indent.slice(newBase.length);
    const parent = ordered.find(depth => relative.startsWith(depth));
    if (parent === undefined || (parent !== relative && !stableStyle)) return;
    newLines[i] = depths.get(parent) + relative.slice(parent.length) + line.slice(indent.length);
  }
  return newLines.join('\n');
}

function flexibleMatches(lines, oldText) {
  const trailing = oldText.endsWith('\n');
  const oldLines = (trailing ? oldText.slice(0, -1) : oldText).split('\n');
  const keys = oldLines.map(line => line.trim());
  if (!keys.some(Boolean)) return [];
  const trimmed = lines.map(item => item.line.trim());
  const matches = [];
  for (let i = 0; i + keys.length <= lines.length - Number(trailing); i++) {
    if (!keys.every((key, j) => trimmed[i + j] === key)) continue;
    const window = lines.slice(i, i + keys.length);
    const last = window.at(-1);
    matches.push({
      start: window[0].offset,
      length: last.offset + last.line.length + Number(trailing) - window[0].offset,
      reindent: replacement => reindent(oldLines, window.map(item => item.line), replacement),
    });
  }
  return matches;
}

function missHint(text, lines, oldText, newText) {
  const key = line => normalizeForFuzzyMatch(line).replace(/\s+/gu, ' ').trim();
  const replacement = normalizeForFuzzyMatch(newText).trim();
  if (replacement && (replacement.length >= 20
    ? normalizeForFuzzyMatch(text).includes(replacement)
    : lines.some(item => normalizeForFuzzyMatch(item.line).trim() === replacement))) {
    return ' The replacement text is already in the file. The edit may already have been applied.';
  }
  const oldLines = oldText.split('\n');
  if (oldLines.at(-1) === '') oldLines.pop();
  const wanted = oldLines.map((line, i) => ({key: key(line), i}))
    .filter(item => /[\p{L}\p{N}]/u.test(item.key));
  const keys = lines.map(item => key(item.line));
  const positions = new Map();
  for (const item of wanted) positions.set(item.key, []);
  for (const [i, value] of keys.entries()) positions.get(value)?.push(i);
  const votes = new Map();
  for (const item of wanted) {
    for (const i of positions.get(item.key)) {
      const first = i - item.i;
      if (first >= 0) votes.set(first, (votes.get(first) || 0) + 1);
    }
  }
  const [start, count] = [...votes].reduce((best, vote) => vote[1] > best[1] ? vote : best, [-1, 0]);
  let first = start;
  let length = oldLines.length;
  if (count === 0 || count * 2 < wanted.length) {
    // A single mistyped line has no exact vote. Use similarity only for
    // diagnostics, never for selecting where to write.
    if (wanted.length !== 1) return '';
    const search = wanted[0].key;
    const originalSearch = oldLines[wanted[0].i];
    let best = Infinity;
    let originalBest = Infinity;
    first = -1;
    for (const [i, value] of keys.entries()) {
      const max = Math.floor(Math.max(search.length, value.length) * 0.2);
      if (!max || Math.abs(search.length - value.length) > max) continue;
      const changes = diffChars(search, value, {maxEditLength: max});
      if (!changes) continue;
      const distance = changes.reduce((sum, part) => part.added || part.removed ? sum + part.count : sum, 0);
      if (distance > best) continue;
      const originalChanges = diffChars(originalSearch, lines[i].line,
        distance === best ? {maxEditLength: originalBest} : {});
      if (!originalChanges) continue;
      const originalDistance = originalChanges.reduce(
        (sum, part) => part.added || part.removed ? sum + part.count : sum, 0);
      if (distance < best || originalDistance < originalBest) {
        first = i;
        best = distance;
        originalBest = originalDistance;
      }
    }
    length = 1;
  }
  if (first < 0) return '';
  const last = Math.min(first + length, lines.length);
  const location = last === first + 1 ? 'line ' + last : 'lines ' + (first + 1) + '-' + last;
  return '\nClosest region: ' + location + '. Check the text and indentation there.';
}

export function planEdits(text, edits, file) {
  if (!Array.isArray(edits) || !edits.length) throw new Error('The edits array must contain at least one replacement.');
  const replacements = [];
  const lines = indexedLines(text);
  let folded;
  let indentationMatches = 0;
  for (const [i, spec] of edits.entries()) {
    const oldText = normalizeToLF(spec.oldText);
    const newText = normalizeToLF(spec.newText);
    const label = 'Edit ' + (i + 1) + ' in ' + file + ': ';
    if (!oldText) throw new Error(label + 'oldText must be non-empty.');
    let matches = occurrences(text, oldText).map(start => ({start, length: oldText.length}));
    const exact = matches.length > 0;
    if (spec.replaceAll && !exact) {
      throw new Error(label + 'could not find an exact match for oldText. Check whitespace or omit replaceAll.');
    }
    if (!matches.length) {
      const normalized = normalizeForFuzzyMatch(oldText);
      folded ??= normalizeForFuzzyMatch(text);
      if (normalized) {
        const foldedLines = indexedLines(folded);
        for (const index of occurrences(folded, normalized)) {
          const start = originalOffset(lines, foldedLines, index);
          const end = originalOffset(lines, foldedLines, index + normalized.length);
          if (start !== undefined && end !== undefined && end > start) matches.push({start, length: end - start});
        }
      }
    }
    if (!matches.length) matches = flexibleMatches(lines, oldText);
    if (!matches.length) throw new Error(label + 'could not find oldText.' + missHint(text, lines, oldText, newText));
    if (matches.length > 1 && !spec.replaceAll) {
      const listing = matches.map(match => lineIndex(lines, match.start) + 1).join(', ');
      const advice = matches[0].reindent
        ? ' Indentation-tolerant edits require one match. Include more surrounding text.'
        : exact
          ? ' Include more surrounding text or set replaceAll to true.'
          : ' Include more surrounding text or use exact text.';
      throw new Error(label + 'found ' + matches.length + ' matches at lines ' + listing + '.' + advice);
    }
    for (const match of matches) {
      const adjusted = match.reindent ? match.reindent(newText) : newText;
      if (adjusted === undefined) throw new Error(label + 'could not preserve the indentation structure. Use exact indentation.');
      if (match.reindent) indentationMatches++;
      replacements.push({matchIndex: match.start, matchLength: match.length, newText: adjusted});
    }
  }
  replacements.sort((a, b) => a.matchIndex - b.matchIndex);
  let cursor = 0;
  let result = '';
  for (const item of replacements) {
    if (item.matchIndex < cursor) throw new Error('Edit ranges in ' + file + ' overlap. Use one edit for an overlapping block.');
    result += text.slice(cursor, item.matchIndex) + item.newText;
    cursor = item.matchIndex + item.matchLength;
  }
  result += text.slice(cursor);
  if (result === text) throw new Error('No changes to apply in ' + file + '.');
  return {result, replacements, indentationMatches};
}

export function createEditToolDefinition(cwd, {operations = defaultOperations} = {}) {
  const base = createBaseEdit(cwd);
  const item = base.parameters.properties.edits.items;
  const parameters = {...base.parameters, properties: {...base.parameters.properties,
    edits: {...base.parameters.properties.edits, items: {...item, properties: {...item.properties,
      replaceAll: {type: 'boolean', description: 'Replace every exact match for this edit. Defaults to false.'},
    }}},
  }};
  const synopsis = 'Edit a file with targeted replacements. Use exact context, or replaceAll in an edits[] entry to replace repeated exact text.';
  return {
    ...base,
    parameters,
    description: synopsis + ' Batch disjoint edits against the original file. The tool preserves its encoding and line endings.',
    promptSnippet: synopsis,
    promptGuidelines: ['Use edit for targeted changes. Keep each edits[] match short and non-overlapping.'],
    async execute(_id, input, signal, _update, ctx) {
      const target = resolveToCwd(input.path, ctx?.cwd || cwd);
      return withFileMutationQueue(target, async () => {
        signal?.throwIfAborted();
        await operations.access(target);
        signal?.throwIfAborted();
        const bytes = await operations.readFile(target);
        signal?.throwIfAborted();
        const file = decodeEditableText(bytes, input.path);
        const original = normalizeToLF(file.text);
        const {result, replacements, indentationMatches} = planEdits(original, input.edits, input.path);
        const next = file.encode(original === file.text ? result : applyReplacementsToOriginal(file.text, replacements));
        const details = generateEditDiff(input.path, original, result, replacements);
        signal?.throwIfAborted();
        await operations.writeFile(target, next);
        signal?.throwIfAborted();
        const note = indentationMatches ? ' Used indentation-tolerant matching.' : '';
        return {content: [{type: 'text', text: 'Successfully replaced ' + replacements.length +
          ' block(s) in ' + input.path + '.' + note}], details};
      });
    },
  };
}

// Pi resolves the workspace path and serializes this entire operation with edit.
async function writeText(target, content, signal, {readExisting = readFile, acp}) {
  signal?.throwIfAborted();
  let bytes;
  try {
    bytes = await readExisting(target);
  } catch (error) {
    if (error.code !== 'ENOENT') throw error;
  }
  signal?.throwIfAborted();
  let output = content;
  if (bytes) {
    const file = decodeEditableText(bytes, target, acp);
    signal?.throwIfAborted();
    // Use the first original line ending, including lone CR. Without one keep incoming endings.
    const eol = file.text.match(/\r\n?|\n/)?.[0];
    const body = content.replace(/^\ufeff/, '');
    output = file.encode(eol ? normalizeToLF(body).replaceAll('\n', eol) : body);
  }
  signal?.throwIfAborted();
  await writeFile(target, output);
}

export function editToolExtension(pi, options = {}) {
  const cwd = process.cwd();
  pi.registerTool(createEditToolDefinition(cwd));
  pi.registerTool({
    ...createWriteToolDefinition(cwd),
    execute(id, input, signal, update, ctx) {
      // Pi's operations interface omits the signal. Bind it per invocation, even while queued.
      const tool = createWriteToolDefinition(cwd, {operations: {
        mkdir: dir => mkdir(dir, {recursive: true}),
        writeFile: (target, content) => writeText(target, content, signal, options),
      }});
      return tool.execute(id, input, signal, update, ctx);
    },
  });
}
