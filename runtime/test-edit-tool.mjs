import assert from 'node:assert/strict';
import {mkdtemp, readFile, rm, writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import test from 'node:test';
import iconv from 'iconv-lite';
import {createEditToolDefinition, planEdits} from './edit-tool.mjs';
import {decodeEditableText, windowsAnsiCodePage} from './editable-text.mjs';

function replace(oldText, newText, replaceAll) {
  return {oldText, newText, replaceAll};
}

async function workspace(t, bytes) {
  const cwd = await mkdtemp(join(tmpdir(), 'umeko-edit-'));
  t.after(() => rm(cwd, {recursive: true, force: true}));
  const path = 'input.txt';
  const file = join(cwd, path);
  const tool = createEditToolDefinition(cwd);
  await writeFile(file, bytes);
  return {
    run: (edits, signal) => tool.execute('id', {path, edits}, signal),
    read: () => readFile(file),
  };
}

test('replaces every exact match or returns all matching line numbers', () => {
  const original = 'one\nkeep\none\none';
  assert.throws(() => planEdits(original, [replace('one', 'two')], 'x'), /lines 1, 3, 4/);
  assert.equal(planEdits(original, [replace('one', 'two', true)], 'x').result, 'two\nkeep\ntwo\ntwo');
});

test('replaceAll refuses fuzzy and indentation-only matches without writing', async t => {
  const original = Buffer.from('name = 11\r\nname = 1\r\n\talpha\r\n');
  const fixture = await workspace(t, original);
  for (const oldText of ['name = 1 ', 'name = １', '   alpha']) {
    await assert.rejects(fixture.run([replace(oldText, 'name = 2', true)]), /exact match.*replaceAll/);
    assert.deepEqual(await fixture.read(), original);
  }
});

test('mismatch reports only the closest line range without exposing adjacent content', async t => {
  const original = Buffer.from('before\nprivate_value = dummy-token-739\nsize = 12\nafter\n');
  const fixture = await workspace(t, original);
  await assert.rejects(fixture.run([replace('missing\nsize = 12', 'updated')]), error => {
    assert.doesNotMatch(error.message, /private_value|dummy-token-739|size = 12|before|after/);
    assert.match(error.message, /Closest region: lines 2-3\b/);
    return true;
  });
  assert.deepEqual(await fixture.read(), original);
});

test('preserves Makefile tabs, Python nesting and YAML indentation', async t => {
  const original = '\ufefftarget:\r\n\t@echo old  \nif ok:\r\n    if good:\n        value = 1\r\nouter:\r\n  inner:\n    value: 1';
  const fixture = await workspace(t, Buffer.from(original));
  const result = await fixture.run([
    replace('  @echo old', '  @echo new'),
    replace(' if good:\n   value = 1', ' if good:\n   value = 2'),
    replace(' inner:\n   value: 1', ' inner:\n   value: 2'),
  ]);
  assert.match(result.content[0].text, /indentation-tolerant/);
  // Pi uses the starting line's ending for the added line breaks within a replacement.
  assert.equal((await fixture.read()).toString(),
    '\ufefftarget:\r\n\t@echo new\nif ok:\r\n    if good:\n        value = 2\r\nouter:\r\n  inner:\n    value: 2');
});

test('fuzzy punctuation does not normalize untouched characters in the same line', () => {
  const source = ' untouchedＡ — here “old” Ｂ  \n';
  assert.equal(planEdits(source, [replace('"old"', '"new"')], 'x').result,
    ' untouchedＡ — here "new" Ｂ  \n');
});

test('misses identify an already applied edit or the closest numbered line', () => {
  const source = 'alpha\nname = the_expected_word\nsize = 12\nomega\n';
  assert.throws(() => planEdits(source, [replace('missing', 'size = 12')], 'x'), /already in the file/);
  assert.throws(() => planEdits(source, [replace('name = the_expectd_word', 'name = fixed')], 'x'),
    /Closest region: line 2\. Check the text and indentation there\.$/);
  assert.throws(() => planEdits(source, [replace('name = the_expectd_word\nsize = 12', 'name = fixed')], 'x'),
    /Closest region: lines 2-3\. Check the text and indentation there\.$/);
});

test('ambiguous region, overlapping inputs and cancellation leave the entire file unchanged', async t => {
  const original = Buffer.from('\talpha\r\n  beta\n\talpha\r\n');
  const fixture = await workspace(t, original);
  await assert.rejects(fixture.run([replace('   alpha', '   changed', true)]), /exact match.*replaceAll/);
  await assert.rejects(fixture.run([replace('   alpha', '   changed')]), /lines 1, 3.*one match/);
  await assert.rejects(fixture.run([replace('beta', 'yes'), replace('  beta', 'anything')]), /overlap/);
  await assert.rejects(fixture.run([replace('beta', 'after')], AbortSignal.abort()), /abort/i);
  assert.deepEqual(await fixture.read(), original);
});

test('enforces the system ANSI policy and rejects unrepresentable GBK replacements', async t => {
  const text = '中文文件\r\nold = 1\r\n';
  const bytes = iconv.encode(text, 'cp936');
  const fixture = await workspace(t, bytes);
  if (windowsAnsiCodePage() !== 936) {
    await assert.rejects(fixture.run([replace('old = 1', 'old = 2')]), /requires Windows ANSI code page 936/);
    assert.deepEqual(await fixture.read(), bytes);
    return;
  }
  await fixture.run([replace('old = 1', 'old = 2')]);
  const expected = iconv.encode(text.replace('old = 1', 'old = 2'), 'cp936');
  assert.deepEqual(await fixture.read(), expected);
  await assert.rejects(fixture.run([replace('old = 2', 'old = 😀')]), /cannot be represented in GBK/);
  assert.deepEqual(await fixture.read(), expected);
});

test('ordinary GBK shared with Big5 is editable only on ANSI code page 936', () => {
  const text = '中文文件\r\nold = 1\r\n保留原字节\r\n';
  const bytes = iconv.encode(text, 'cp936');
  assert.doesNotMatch(iconv.decode(bytes, 'big5'), /\ufffd/);
  const editable = decodeEditableText(bytes, 'input.txt', 936);
  assert.equal(editable.text, text);
  assert.deepEqual(editable.encode(text.replace('old = 1', 'old = 2')),
    iconv.encode(text.replace('old = 1', 'old = 2'), 'cp936'));
  assert.throws(() => editable.encode(text + '😀'), /cannot be represented in GBK/);
  assert.throws(() => decodeEditableText(bytes, 'input.txt', 1252), /requires Windows ANSI code page 936/);
});

test('retains the BOM and byte order of UTF-16LE and UTF-16BE', async t => {
  for (const encoding of ['utf-16le', 'utf-16be']) {
    await t.test(encoding, async t => {
      const input = '甲\r\nold\n乙';
      const bytes = iconv.encode(input, encoding, {addBOM: true});
      const fixture = await workspace(t, bytes);
      await fixture.run([replace('old', 'new')]);
      assert.deepEqual(await fixture.read(), iconv.encode(input.replace('old', 'new'), encoding, {addBOM: true}));
    });
  }
});

test('refuses ambiguous Big5, Shift-JIS and malformed UTF-8 bytes', async t => {
  for (const [encoding, bytes] of [
    ['Big5', iconv.encode('中文\nold', 'big5')],
    ['Shift-JIS', iconv.encode('日本語\nold', 'shift_jis')],
    ['UTF-8', Buffer.from([0xef, 0xbb, 0xbf, 0xff, 0x0a, 0x6f, 0x6c, 0x64])],
  ]) {
    await t.test(encoding, async t => {
      assert.throws(() => decodeEditableText(bytes, 'input.txt', 936), /unchanged/);
      const fixture = await workspace(t, bytes);
      await assert.rejects(fixture.run([replace('old', 'new')]), /unchanged/);
      assert.deepEqual(await fixture.read(), bytes);
    });
  }
});
