import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {constants as fsConstants} from 'node:fs';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import {fileURLToPath} from 'node:url';

import {cleanupStartup, removeTreePaced, updateLockPath} from '../runtime/update-cleanup.mjs';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const ENGINE = path.join(ROOT, 'runtime', 'update-engine.mjs');

async function exists(target) {
  try {
    await fs.lstat(target);
    return true;
  } catch (error) {
    if (error.code === 'ENOENT') return false;
    throw error;
  }
}

async function createNestedBackup(root, {dirs = 12, filesPerDir = 15, readonlyEvery = 5} = {}) {
  let count = 0;
  for (let d = 0; d < dirs; d++) {
    const folder = path.join(root, `level-${d % 3}`, `sub-${d}`);
    await fs.mkdir(folder, {recursive: true});
    for (let f = 0; f < filesPerDir; f++) {
      const file = path.join(folder, `item-${f}.dat`);
      await fs.writeFile(file, `payload-${d}-${f}`);
      count++;
      if (readonlyEvery > 0 && count % readonlyEvery === 0) {
        await fs.chmod(file, 0o444);
      }
    }
  }
  return count;
}

async function makeStartupFixture(base) {
  const install = path.join(base, 'Umeko');
  const profile = path.join(base, 'profile');
  const updates = path.join(base, 'cache', 'updates');
  const downloads = path.join(base, 'downloads', 'Umeko');
  const backup = path.join(base, 'Umeko.previous-12345678-1234-1234-1234-123456789abc');
  await Promise.all([install, profile, updates, downloads, backup].map(d => fs.mkdir(d, {recursive: true})));
  const info = {
    version: '1.2.3',
    system: {win32: 'Windows', darwin: 'Darwin', linux: 'Linux'}[process.platform],
    architecture: process.arch,
  };
  const exeName = process.platform === 'win32' ? 'Umeko.exe' : 'Umeko';
  for (const dir of [install, backup]) {
    await fs.writeFile(path.join(dir, 'build-info.json'), JSON.stringify(info));
    await fs.writeFile(path.join(dir, exeName), 'binary');
  }
  await fs.writeFile(path.join(profile, 'settings.json'), '{}');
  return {
    install,
    profile,
    updates,
    downloads,
    backup,
    context: {
      installDir: install,
      executable: path.join(install, exeName),
      resourceRelative: '.',
      profileDir: profile,
      version: '1.2.3',
      updatesDir: updates,
      downloadsDir: downloads,
      keepDownloadedArchives: true,
    },
  };
}

test('removeTreePaced deletes nested trees with read-only files in paced batches', async t => {
  const base = await fs.mkdtemp(path.join(os.tmpdir(), 'umeko-paced-rm-'));
  t.after(() => fs.rm(base, {recursive: true, force: true}));

  const target = path.join(base, 'backup');
  const fileCount = await createNestedBackup(target, {dirs: 10, filesPerDir: 12, readonlyEvery: 4});
  const yields = [];
  let batches = 0;

  await removeTreePaced(target, {
    batchSize: 25,
    yieldMs: 4,
    wait: async ms => { yields.push(ms); },
    onBatch: () => { batches++; },
  });

  assert.equal(await exists(target), false, 'backup tree should be completely removed');
  assert.ok(batches >= Math.floor(fileCount / 25), `expected paced batches, got ${batches}`);
  assert.equal(yields.length, batches);
  assert.ok(yields.every(ms => ms === 4));
});

test('removeTreePaced unlinks symlinks/junctions without deleting external target files', async t => {
  const base = await fs.mkdtemp(path.join(os.tmpdir(), 'umeko-paced-link-'));
  t.after(() => fs.rm(base, {recursive: true, force: true}));

  const target = path.join(base, 'backup');
  const external = path.join(base, 'external-user-data');
  await fs.mkdir(target, {recursive: true});
  await fs.mkdir(external, {recursive: true});
  const sentinel = path.join(external, 'keep.txt');
  await fs.writeFile(sentinel, 'do-not-delete');
  await fs.writeFile(path.join(target, 'normal.txt'), 'delete-me');

  const linkPath = path.join(target, 'linked-dir');
  await fs.symlink(external, linkPath, process.platform === 'win32' ? 'junction' : 'dir');

  await removeTreePaced(target, {batchSize: 4, yieldMs: 0});

  assert.equal(await exists(target), false);
  assert.equal(await fs.readFile(sentinel, 'utf8'), 'do-not-delete');
});

test('removeTreePaced preserves symlink target mode, skips failed ancestor ENOTEMPTY retries, and aborts during backoff', async t => {
  const base = await fs.mkdtemp(path.join(os.tmpdir(), 'umeko-paced-edge-'));
  t.after(async () => {
    // Restore permissions before cleanup in case a sub-test left a read-only dir.
    const restore = async dir => {
      await fs.chmod(dir, 0o777).catch(() => {});
      for (const entry of await fs.readdir(dir, {withFileTypes: true}).catch(() => [])) {
        if (entry.isDirectory() && !entry.isSymbolicLink()) await restore(path.join(dir, entry.name));
      }
    };
    await restore(base);
    await fs.rm(base, {recursive: true, force: true});
  });

  // 1) Symlink target mode preservation + read-only parent directory handling (POSIX).
  if (process.platform !== 'win32') {
    const target = path.join(base, 'ro-parent-tree');
    const roDir = path.join(target, 'locked-dir');
    const external = path.join(base, 'external.txt');
    await fs.mkdir(roDir, {recursive: true});
    await fs.writeFile(external, 'immutable');
    await fs.chmod(external, 0o444);
    await fs.symlink(external, path.join(roDir, 'link-to-external'));
    await fs.writeFile(path.join(roDir, 'plain.txt'), 'remove');
    await fs.chmod(roDir, 0o555);

    await removeTreePaced(target, {batchSize: 8, yieldMs: 0});
    assert.equal(await exists(target), false, 'read-only parent directory tree should be deleted');
    const extStat = await fs.lstat(external);
    assert.equal(extStat.mode & 0o777, 0o444, 'symlink target permissions must not be clobbered by chmod');
  }

  // 2) Failed child skips ancestor ENOTEMPTY retries (does not multiply retry budget by depth).
  {
    const deep = path.join(base, 'deep-busy');
    const leafDir = path.join(deep, 'a', 'b', 'c', 'd');
    await fs.mkdir(leafDir, {recursive: true});
    const busyFile = path.join(leafDir, 'locked.bin');
    await fs.writeFile(busyFile, 'busy');
    let handle = null;
    if (process.platform === 'win32') {
      // Open without sharing (UV_FS_O_EXLOCK) so Windows blocks unlink with EBUSY/EPERM.
      handle = await fs.open(busyFile, fsConstants.O_RDWR | 0x10000000);
    }
    const waitCalls = [];
    try {
      if (process.platform === 'win32') {
        const budget = {left: 100000};
        await assert.rejects(
          () => removeTreePaced(deep, {
            batchSize: 64,
            yieldMs: 0,
            budget,
            wait: async ms => { waitCalls.push(ms); },
          }),
        );
        // Only the single busy leaf may retry (<= 10 attempts); the 5 ancestor dirs must NOT burn retries!
        assert.ok(waitCalls.length <= 10, `ancestors burned extra ENOTEMPTY retries: ${waitCalls.length} waits`);
      }
    } finally {
      await handle?.close();
    }
  }

  // 3) Abort during sleep/yield backoff exits immediately (<300ms, not full 5000ms yield).
  {
    const slow = path.join(base, 'slow-yield');
    await fs.mkdir(slow, {recursive: true});
    for (let i = 0; i < 6; i++) {
      await fs.writeFile(path.join(slow, `f-${i}.txt`), 'x');
    }
    const controller = new AbortController();
    const t0 = Date.now();
    setTimeout(() => controller.abort(), 35);
    await assert.rejects(
      () => removeTreePaced(slow, {batchSize: 1, yieldMs: 5000, signal: controller.signal}),
      err => err.code === 'ABORT_ERR',
    );
    const elapsed = Date.now() - t0;
    assert.ok(elapsed < 1000, `abort during backoff took too long: ${elapsed}ms`);
  }
});

test('cleanupStartup aborts cleanly mid-sweep, releases lock, and resumes on next start', async t => {
  const base = await fs.mkdtemp(path.join(os.tmpdir(), 'umeko-paced-abort-'));
  t.after(() => fs.rm(base, {recursive: true, force: true}));

  const {install, backup, context} = await makeStartupFixture(base);
  await createNestedBackup(path.join(backup, '_internal'), {dirs: 12, filesPerDir: 15, readonlyEvery: 6});

  const controller = new AbortController();
  const logs = [];
  let batchesSeen = 0;

  const first = await cleanupStartup(context, {
    log: entry => logs.push(entry),
    signal: controller.signal,
    batchSize: 10,
    yieldMs: 0,
    onBatch: () => {
      batchesSeen++;
      if (batchesSeen === 2) controller.abort();
    },
  });

  assert.equal(first.aborted, true);
  assert.ok(logs.some(entry => entry.kind === 'aborted'));
  assert.equal(await exists(backup), true, 'partially deleted backup should remain for next start');
  const marker = path.join(base, '.' + path.basename(backup) + '.deleting');
  assert.equal(await exists(marker), true, 'deleting marker should be preserved for resume');
  assert.equal(await exists(updateLockPath(install)), false, 'install lock must be released on abort');

  const second = await cleanupStartup(context, {
    log: () => {},
    batchSize: 32,
    yieldMs: 0,
  });
  assert.ok(second.removed.some(p => path.basename(p) === path.basename(backup)));
  assert.equal(await exists(backup), false, 'second start must finish removing interrupted backup');
  assert.equal(await exists(marker), false, 'deleting marker must be cleaned once backup is gone');
});

test('update-engine cleanup-startup responds to stdin abort and releases install lock', async t => {
  const base = await fs.mkdtemp(path.join(os.tmpdir(), 'umeko-engine-abort-'));
  t.after(() => fs.rm(base, {recursive: true, force: true}));

  const {install, backup, context} = await makeStartupFixture(base);
  await createNestedBackup(path.join(backup, '_internal'), {dirs: 20, filesPerDir: 25, readonlyEvery: 10});

  const jobFile = path.join(base, 'cleanup-job.json');
  await fs.writeFile(jobFile, JSON.stringify(context));

  const child = spawn(process.execPath, [ENGINE, 'cleanup-startup', jobFile], {
    stdio: ['pipe', 'pipe', 'pipe'],
    env: {
      ...process.env,
      UMEKO_CLEANUP_BATCH_SIZE: '8',
      UMEKO_CLEANUP_YIELD_MS: '20',
    },
    windowsHide: true,
  });

  // Let cleanup start deleting a couple batches, then request graceful abort.
  await new Promise(resolve => setTimeout(resolve, 120));
  child.stdin.write('abort\n');
  child.stdin.end();

  const exitCode = await new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      child.kill();
      reject(new Error('cleanup-startup did not exit promptly on stdin abort'));
    }, 10000);
    child.once('exit', code => {
      clearTimeout(timer);
      resolve(code);
    });
  });

  assert.equal(exitCode, 0, 'graceful abort must exit cleanly with code 0');
  assert.equal(await exists(updateLockPath(install)), false, 'install lock must be released after abort');

  // A subsequent un-aborted run must finish removing any remaining backup files.
  const finish = await cleanupStartup(context, {log: () => {}, batchSize: 64, yieldMs: 0});
  assert.equal(await exists(backup), false);
  assert.equal(finish.failed.length, 0);
});
