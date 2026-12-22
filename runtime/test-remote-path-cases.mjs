// Runs the shared path case table against runtime/remote-paths.mjs.
// tests/test_remote_paths.py runs the same table against app/remote_paths.py,
// so both implementations must give the same answer for every case.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import {
  isWindowsRemotePath, normalizeRemotePath, joinRemotePath, joinRemoteRel,
  remoteDirname, remotePathBase, relPathUnder, resolveRemoteWorkspacePath,
} from './remote-paths.mjs';

const table = JSON.parse(fs.readFileSync(new URL('../tests/fixtures/remote-path-cases.json', import.meta.url), 'utf8'));

const functions = {
  isWindows: (value) => isWindowsRemotePath(value),
  normalize: (value, platform) => normalizeRemotePath(value, platform ?? undefined),
  join: (dir, name, platform) => joinRemotePath(dir, name, platform),
  joinRel: (base, rel, platform) => joinRemoteRel(base, rel, platform),
  dirname: (value, platform) => remoteDirname(value, platform),
  baseName: (value) => remotePathBase(value),
  relPathUnder: (root, value) => relPathUnder(root, value),
};

test('shared remote path cases', () => {
  assert.ok(table.cases.length >= 60);
  for (const item of table.cases) {
    const label = `${item.fn}(${JSON.stringify(item.args)}${item.opts ? ', ' + JSON.stringify(item.opts) : ''})`;
    const run = () => item.fn === 'resolve'
      ? resolveRemoteWorkspacePath(item.args[0], item.args[1], item.opts || {})
      : functions[item.fn](...item.args);
    if (item.error) {
      assert.throws(run, Error, label);
    } else {
      assert.deepEqual(run(), item.expect, label);
    }
  }
});
