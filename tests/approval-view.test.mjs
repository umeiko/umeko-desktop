import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';

// The dialog's QML library is plain JS once its pragma is removed.
const source = readFileSync(new URL('../app/qml/approval-view.js', import.meta.url), 'utf8').replace('.pragma library', '');
const context = vm.createContext({});
vm.runInContext(source, context);
const present = request => JSON.parse(JSON.stringify(context.present(request)));

test('Pi tool approvals split reason and command; other Pi dialogs are unchanged', () => {
  assert.deepEqual(present({ method: 'confirm', detail: '原因：递归删除的目标是 Umeko 数据。\n\n原始命令：\nrm -rf ~/.umeko' }).sections, [
    { label: '原因', text: '递归删除的目标是 Umeko 数据。', mono: false },
    { label: '原始命令', text: 'rm -rf ~/.umeko', mono: true },
  ]);
  assert.deepEqual(present({ method: 'confirm', detail: 'Reason: Writes outside.\n\nOriginal path/input:\n../x' }).sections, [
    { label: '原因', text: 'Writes outside.', mono: false },
    { label: 'Original path/input', text: '../x', mono: true },
  ]);
  assert.deepEqual(present({ method: 'confirm', detail: '插件 demo 想要读取剪贴板内容。' }), { structured: false });
  assert.deepEqual(present({ method: 'input', detail: '原因：x\n\n原始命令：\ny' }), { structured: false });
  assert.deepEqual(present({}), { structured: false });
});

test('a reusable Pi approval displays plain command text in either language', () => {
  for (const detail of ['Reason: Ask mode.\n\nOriginal command:\ngit status -s', '原因：询问模式。\n\n原始命令：\ngit status -s']) {
    const view = present({ method: 'confirm', detail, rememberPrefix: 'git status' });
    assert.equal(context.isRememberablePrefix('git status'), true);
    assert.deepEqual(view.sections.at(-1), { label: '以后允许的命令前缀', text: 'git status', mono: true });
    const legacy = present({ method: 'confirm', detail, rememberPrefix: '["git","status"]' });
    assert.equal(context.isRememberablePrefix('["git","status"]'), false);
    assert.equal(legacy.sections.length, 2);
  }
});
