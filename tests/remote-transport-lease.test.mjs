import test from 'node:test';
import assert from 'node:assert/strict';
import {mkdtempSync, rmSync, writeFileSync} from 'node:fs';
import {createHash} from 'node:crypto';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {RemoteConnection} from '../runtime/remote-transport.mjs';

test('remote engine upload leases cover streaming and SFTP transfers and always release', async t => {
  const root = mkdtempSync(join(tmpdir(), 'umeko-remote-lease-'));
  t.after(() => rmSync(root, {recursive:true, force:true}));
  const asset = join(root, 'engine.tar.gz'); writeFileSync(asset, 'remote engine fixture');
  const sha = createHash('sha256').update('remote engine fixture').digest('hex');
  for (const sftp of [false, true]) {
    const calls = [];
    const connection = new RemoteConnection({host:'fixture', platform:'linux'}, {
      managedAssets:{'linux-x64':'stale'}, assetSha256:sha, requireManagedAsset:true,
      acquireRuntimeLease:async args => { calls.push(['acquire', args]); return {leaseId:'remote-lease', paths:{asset}}; },
      releaseRuntimeLease:async args => { calls.push(['release', args]); },
    });
    connection._progress = () => {};
    connection._state = () => {};
    connection._stagedUpload = async () => sftp ? 'fresh' : 'complete';
    connection._sftpUpload = async () => { calls.push(['sftp']); };
    connection._ssh = async (_, options) => { calls.push(options.inputFile ? ['stream',options.inputFile] : ['install']); };
    await connection._install({arch:'x64', root:'/remote/root', binary:'/remote/root/codex-exec-server'}, 'upload-id', sftp, 'bootstrap-owner');
    assert.deepEqual(calls.map(([name])=>name), ['acquire',sftp ? 'sftp' : 'stream','release','install']);
    assert.equal(calls[0][1].capability, 'remote-engine');
    assert.equal(calls[0][1].assetId, 'remote-engine-linux-x64');
    assert.deepEqual(Object.keys(calls[0][1]).sort(), ['assetId','capability']);
    const release = calls.find(([name]) => name === 'release');
    assert.equal(release[1].leaseId, 'remote-lease');
    assert.deepEqual(Object.keys(release[1]), ['leaseId']);
  }
});

test('an abort during acquisition still releases the exact architecture before any transfer', async () => {
  const calls = [];
  const connection = new RemoteConnection({host:'fixture', platform:'windows'}, {
    localCapabilitiesRoot:'managed',
    acquireRuntimeLease:async args => {
      calls.push(args.assetId);
      connection.controller.abort();
      return {ok:true, leaseId:'arm', paths:{asset:'unused'}};
    },
    releaseRuntimeLease:async args => { calls.push(args.leaseId); },
  });
  await assert.rejects(connection._install({arch:'arm64'}, 'upload', true, 'owner'), {name:'AbortError'});
  assert.deepEqual(calls, ['remote-engine-windows-arm64','arm']);
});

test('unmanaged fallback ignores stale catalog paths and preserves the install prompt', async t => {
  const root = mkdtempSync(join(tmpdir(), 'umeko-missing-'));
  t.after(() => rmSync(root, {recursive:true, force:true}));
  const connection = new RemoteConnection({host:'fixture', platform:'linux'}, {
    assetsDir:root, cacheDir:root, requireManagedAsset:true,
    managedAssets:{'linux-x64':'stale'},
    acquireRuntimeLease:async () => ({ok:true, unmanaged:true}),
  });
  await assert.rejects(connection._install({arch:'x64'}, 'upload', false, 'owner'), {code:'REMOTE_ENGINE_REQUIRED'});
});

test('remote upload releases its local lease when transfer fails', async t => {
  const root = mkdtempSync(join(tmpdir(), 'umeko-remote-lease-error-'));
  t.after(() => rmSync(root, {recursive:true, force:true}));
  const asset = join(root, 'engine.tar.gz'); writeFileSync(asset, 'remote engine fixture');
  const sha = createHash('sha256').update('remote engine fixture').digest('hex');
  const calls = [];
  const connection = new RemoteConnection({host:'fixture', platform:'linux'}, {
    managedAssets:{'linux-x64':asset}, assetSha256:sha,
    acquireRuntimeLease:async args => { calls.push(['acquire', args]); return {leaseId:'remote-lease', paths:{asset}}; },
    releaseRuntimeLease:async args => { calls.push(['release', args]); },
  });
  connection._progress = () => {}; connection._state = () => {};
  connection._ssh = async () => { throw new Error('upload failed'); };
  await assert.rejects(connection._install({arch:'x64', root:'/remote/root', binary:'/remote/root/codex-exec-server'}, 'upload-id', false, 'bootstrap-owner'), /upload failed/);
  assert.deepEqual(calls.map(([name])=>name), ['acquire','release']);
});
