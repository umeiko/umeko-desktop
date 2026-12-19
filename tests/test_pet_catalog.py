import hashlib
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from concurrent.futures import Future
from pathlib import Path
from threading import Event
from unittest.mock import Mock, patch

from app.pi_runtime import node_executable
from app.desktop_pet import DesktopPet

from PySide6.QtGui import QImage

from app import pet_catalog as pc

ROOT = Path(__file__).resolve().parents[1]


def fixture(folder, identifier='pup', version='1'):
    png = folder / 'idle.png'
    image = QImage(40, 40, QImage.Format_ARGB32)
    image.fill(0)
    image.setPixel(10, 10, 0xffabcdef)
    assert image.save(str(png))
    data = io.BytesIO()
    with zipfile.ZipFile(data, 'w') as archive:
        archive.write(png, 'idle.png')
        archive.writestr('pet.json', json.dumps(dict(format='umeko-pet', version=1, id=identifier,
                         name='Pup', packVersion=version, states={'idle': 'idle.png'})))
    package = data.getvalue()
    row = dict(id='pup', name='Pup', category='animals', description='Test', version='1',
               preview='preview/pup.png', download='dist/pup.zip', bytes=len(package),
               sha256=hashlib.sha256(package).hexdigest())
    return dict(format='umeko-desktop-pets-catalog', version=1, categories=[], pets=[row]), package


class CatalogTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.data, self.package = fixture(self.folder)
        self.row = self.data['pets'][0]
        self.catalog = pc.Catalog(ROOT, self.folder, self.folder)
        self.cancel = Event()

    def test_schema(self):
        self.assertEqual(pc.validate(self.data), [self.row])
        for change in [dict(format='x'), dict(version=True), dict(categories={}), dict(pets={}),
                       dict(pets=[self.row]*2)]:
            with self.assertRaises(ValueError):
                pc.validate({**self.data, **change})
        for key, values in dict(id=['yanami', '../bad'], bytes=[True, 0, pc.MAX_BYTES+1],
                                sha256=['f'*63, 'g'*64, None],
                                preview=['x.png', 'preview/../x.png', 'preview/%2fx.png', '/preview/x.png'],
                                download=['x.zip', 'dist/%5cx.zip', 'dist/x.zip?x', 'dist/..\\a.zip']).items():
            for value in values:
                row = dict(self.row)
                if value is None:
                    del row[key]
                else:
                    row[key] = value
                with self.assertRaises(ValueError):
                    pc.validate(dict(self.data, pets=[row]))

    def test_metadata(self):
        for field, limit in [('name', 80), ('description', 400), ('version', 32), ('category', 48)]:
            with self.assertRaises(ValueError):
                pc.validate(dict(self.data, pets=[dict(self.row, **{field: 'a' * (limit + 1)})]))
        for item in [None, {}, dict(id='a', name='<b>'), dict(id='x'*49, name='x'),
                     dict(id='a', name='x'*81)]:
            with self.assertRaises(ValueError):
                pc.validate(dict(self.data, categories=[item]))

    def test_shutdown(self):
        host = Mock(closed=False, _install_cancel=self.cancel)
        host.catalogUpdated.emit.side_effect = RuntimeError('deleted')
        host.catalogFinished.emit.side_effect = RuntimeError('deleted')
        host.catalog.refresh.return_value = ([], [], False)
        future = Mock()
        future.cancelled.return_value = False
        future.exception.return_value = None
        DesktopPet._refresh_catalog(host, self.cancel)
        host.catalog.refresh.side_effect = OSError()
        DesktopPet._refresh_catalog(host, self.cancel)
        DesktopPet._load_preview(host, self.row, self.cancel)
        DesktopPet._install_done(host, future)
        self.cancel.set()
        DesktopPet._refresh_catalog(host, self.cancel)
        DesktopPet._load_preview(host, self.row, self.cancel)
        DesktopPet._install_done(host, future)
        self.assertEqual(host.catalogUpdated.emit.call_count, 3)
        host.catalogFinished.emit.assert_called_once_with(future)

    def test_dangling_link(self):
        with patch.object(Path, 'is_symlink', return_value=True), patch.object(pc, 'fetch') as fetch:
            with self.assertRaises(ValueError):
                self.catalog.install(self.row, self.cancel)
            fetch.assert_not_called()

    def test_install(self):
        def download(root, path, dest, limit, cancel, timeout=180):
            dest.write_bytes(self.package)
        with patch.object(pc, 'fetch', download):
            for change in [dict(bytes=1), dict(sha256='0'*64), dict(id='wrong'), dict(version='2')]:
                with self.assertRaises(ValueError):
                    self.catalog.install(dict(self.row, **change), self.cancel)
                self.assertFalse(list(self.catalog.staging.iterdir()))
                self.assertFalse((self.catalog.packs / 'pup').exists())
            self.assertEqual(self.catalog.install(self.row, self.cancel)['id'], 'pup')
        with patch.object(pc, 'fetch') as fetch, self.assertRaises(ValueError):
            self.catalog.install(self.row, self.cancel)
        fetch.assert_not_called()
        self.assertTrue((self.catalog.packs / 'pup/pet.json').is_file())

    def test_cancel_and_sweep(self):
        def download(root, path, dest, limit, cancel, timeout=180):
            dest.write_bytes(b'partial')
            cancel.set()
            pc.check_cancel(cancel)
        with patch.object(pc, 'fetch', download), self.assertRaises(InterruptedError):
            self.catalog.install(self.row, self.cancel)
        self.assertFalse(list(self.catalog.staging.iterdir()))
        orphan = self.catalog.staging / 'orphan'
        orphan.mkdir()
        stale = [parent / 'tmp-stale' for parent in
                 (self.catalog.cache, self.catalog.cache / 'previews', self.catalog.staging)]
        for path in stale:
            path.mkdir(parents=True)
        pc.Catalog(ROOT, self.folder, self.folder)
        self.assertFalse(any(path.exists() for path in [orphan, *stale]))

    def test_cache(self):
        def download(root, path, dest, limit, cancel, timeout=180):
            dest.write_bytes(json.dumps(self.data).encode() if path == 'catalog.json'
                             else (self.folder / 'idle.png').read_bytes())
        with patch.object(pc, 'fetch', download):
            self.assertEqual(self.catalog.refresh(self.cancel), ([self.row], [dict(id='animals', name='animals')], False))
            self.assertTrue(self.catalog.preview(self.row, self.cancel).startswith('file:///'))
        with patch.object(pc, 'fetch', side_effect=OSError):
            self.assertEqual(self.catalog.refresh(self.cancel), ([self.row], [dict(id='animals', name='animals')], True))
        path = self.folder / 'bad.png'
        for content in [b'bad', b'x'*(pc.LIMIT+1)]:
            path.write_bytes(content)
            self.assertFalse(pc.valid_png(path))
        QImage(2049, 1, QImage.Format_ARGB32).save(str(path))
        self.assertFalse(pc.valid_png(path))

    def test_transport_retry_policy(self):
        subprocess.run([node_executable(), '--input-type=module', '-e', """
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {Readable} from 'node:stream';
import {fetchPet} from './runtime/pet-catalog.mjs';
const delays = [];
const options = {url:'https://raw.githubusercontent.com/umeiko/umeko-desktop-pets/main/catalog.json',
  destination:process.argv[1], limit:10, retryDelay:ms=>delays.push(ms)};
let calls = 0;
await fetchPet(options, async () => {
  const complete = ++calls === 2;
  return Object.assign(Readable.from([Buffer.from(complete ? 'ok' : 'partial')]), {statusCode:200, complete});
});
assert.equal(await readFile(options.destination, 'utf8'), 'ok');
assert.deepEqual(delays,[500]);
delays.length = 0;
await assert.rejects(fetchPet(options, async () => {
  throw Object.assign(Error('reset'), {code:'ECONNRESET'});
}), /reset/);
assert.deepEqual(delays,[500,1500]);
for (const [message, code] of [['Redirect blocked'],['certificate','CERT_HAS_EXPIRED'],['HTTP 404']]) {
  calls = 0;
  await assert.rejects(fetchPet(options, async () => {
    calls++;
    if (message === 'HTTP 404') return {statusCode:404, destroy(){}};
    throw Object.assign(Error(message), {code});
  }), new RegExp(message));
  assert.equal(calls,1);
}
""", str(self.folder / 'result')], cwd=ROOT, check=True, timeout=10,
                       creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))

    def test_helper_stderr(self):
        runtime = self.folder / 'runtime'
        runtime.mkdir()
        (runtime / 'pet-catalog.mjs').write_text(
            "process.stdin.resume(); process.stderr.write('ECONNRESET https://user:pass@example.invalid/\\n'"
            " + 'x'.repeat(100000)); process.exitCode = 7;")
        with self.assertRaises(OSError) as failure:
            pc.fetch(self.folder, 'catalog.json', self.folder / 'result', 100, self.cancel, timeout=5)
        self.assertEqual(str(failure.exception), 'Download failed (rc=7: ECONNRESET)')

    def test_commit_retry(self):
        target = self.catalog.packs / 'pup'
        rename = Path.rename
        attempts = []

        def busy(source, dest):
            if dest == target:
                attempts.append(dest)
                if len(attempts) == 1:
                    raise PermissionError(str(source))
            return rename(source, dest)

        def download(root, path, dest, limit, cancel, timeout):
            self.assertEqual(timeout, 600)
            dest.write_bytes(self.package)

        with patch.object(pc, 'fetch', download), patch.object(Path, 'rename', busy):
            self.catalog.install(self.row, self.cancel)
        self.assertEqual(len(attempts), 2)
        self.assertTrue((target / 'pet.json').is_file())
        self.assertFalse(list(self.catalog.staging.iterdir()))

    def test_commit_race(self):
        target = self.catalog.packs / 'pup'
        rename = Path.rename

        def busy(source, dest):
            if dest == target:
                target.mkdir()
                raise PermissionError(str(source))
            return rename(source, dest)

        def download(root, path, dest, limit, cancel, timeout):
            dest.write_bytes(self.package)

        with patch.object(pc, 'fetch', download), patch.object(Path, 'rename', busy):
            with self.assertRaisesRegex(ValueError, 'Already installed'):
                self.catalog.install(self.row, self.cancel)
        self.assertFalse(list(target.iterdir()))

    def test_install_diagnostics(self):
        diagnostics = self.folder / 'diagnostics'
        future = Future()
        future.set_exception(OSError(f'Commit failed {self.folder}\nhttps://user:pass@example.invalid/'))
        host = Mock(closed=False, _future=future, _install_cancel=self.cancel, recommendedInstallingId='pup')
        with patch.dict(os.environ, UMEKO_DIAGNOSTICS=str(diagnostics)), \
                self.assertLogs('app.desktop_pet', level='WARNING') as logs:
            DesktopPet._catalog_finished(host, future)
        self.assertEqual(host.recommendedStatus, '下载或校验失败')
        self.assertEqual(diagnostics.read_text(), 'RECOMMENDED_PET_INSTALL_FAILED:pup:OSError: Commit failed\n')
        self.assertEqual(logs.records[0].getMessage(), 'Recommended pet install failed (pup): OSError: Commit failed')

    def test_transport(self):
        subprocess.run([node_executable(), '--input-type=module', '-e', """
import assert from 'node:assert/strict';
import http from 'node:http';
import {fetchPet} from './runtime/pet-catalog.mjs';
import {updateRequest} from './runtime/update-engine.mjs';
const url='https://raw.githubusercontent.com/umeiko/umeko-desktop-pets/main/catalog.json';
for (const bad of [url.replace('https','http'),url.replace('umeiko','other'),url+'?x',url+'#fragment',url.replace('catalog.json','dist/a%2Fb.zip'),url+'/../x'])
  await assert.rejects(fetchPet({url:bad,limit:100},()=>assert.fail()),/Invalid/);
import {Readable} from 'node:stream';
for (const declared of [true,false]) {
  const response=Readable.from([Buffer.alloc(5), Buffer.alloc(6)]);
  response.statusCode=200;
  response.headers=declared ? {'content-length':'11'} : {};
  await assert.rejects(fetchPet({url,destination:process.argv[1],limit:10,retryDelay:()=>assert.fail()},async()=>response),
    declared ? /Unexpected response/ : /Size limit exceeded/);
  assert(response.destroyed);
}
let hits=0;
const server=http.createServer((req,res)=>{
  hits++;
  res.writeHead(302,{Location:'/other'}).write('unbounded');
});
await new Promise(resolve=>server.listen(0,'localhost',resolve));
try {
  await assert.rejects(fetchPet({url,limit:100},(_,opts)=>updateRequest(
    'http://localhost:'+server.address().port+'/',{...opts,proxy:'',allowHttp:true})),/Redirect blocked/);
  assert.equal(hits,1);
  await new Promise((resolve,reject)=>{
    const deadline=setTimeout(()=>reject(Error('Redirect body still open')),1500);
    server.close(()=>{clearTimeout(deadline);resolve();});
  });
} finally {server.close();}
""", str(self.folder / "body")], cwd=ROOT, check=True, timeout=15, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))

    def test_live_node_cancel_and_job_fallback(self):
        from app import windows_job
        runtime = self.folder / 'runtime'
        runtime.mkdir()
        script = runtime / 'pet-catalog.mjs'
        dest = self.folder / 'result'
        script.write_text("import fs from 'node:fs'; fs.writeFileSync(JSON.parse(fs.readFileSync(0)).destination,'ok')")
        processes = []
        popen = subprocess.Popen

        def capture(*args, **kwargs):
            child = popen(*args, **kwargs)
            processes.append(child)
            return child

        with patch.object(windows_job, 'assign_job', side_effect=OSError(), create=True) as assign, \
                patch.object(subprocess, 'Popen', capture):
            pc.fetch(self.folder, 'catalog.json', dest, 100, self.cancel)
            self.assertEqual(dest.read_text(), 'ok')
            script.write_text('process.stdin.resume(); setInterval(()=>{},1000)')
            with patch.object(self.cancel, 'wait', return_value=True), self.assertRaises(InterruptedError):
                pc.fetch(self.folder, 'catalog.json', dest, 100, self.cancel)
            self.assertIsNotNone(processes[1].returncode)
            if pc.sys.platform == 'win32':
                self.assertTrue(assign.called)
                self.assertEqual(processes[2].args[:3], [str(Path(pc.os.environ.get('SystemRoot', 'C:/Windows')) / 'System32' / 'taskkill.exe'), '/PID', str(processes[1].pid)])

    def test_cli_input(self):
        # Import via the real path with argv pointing at a directory alias.
        script = """
import fs from 'node:fs';
import path from 'node:path';
const alias = process.argv[1];
fs.symlinkSync(path.resolve('runtime'), alias, 'junction');
process.argv[1] = path.join(alias, 'pet-catalog.mjs');
await import('./runtime/pet-catalog.mjs');
"""
        for size, expected in [(16384, 1), (16385, 2)]:
            result = subprocess.run([node_executable(), '--input-type=module', '-e', script,
                                     str(self.folder / str(size))], cwd=ROOT,
                                    input=b' ' * size, timeout=5,
                                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            self.assertEqual(result.returncode, expected)

    def test_packaging(self):
        self.assertIn('runtime/pet-catalog.mjs:runtime', (ROOT / 'build.sh').read_text(encoding='utf8'))
        self.assertIn('resources / "runtime/pet-catalog.mjs"', (ROOT / 'scripts/ci-smoke.py').read_text(encoding='utf8'))
        self.assertIn("'pet-catalog.mjs'", (ROOT / 'scripts/umeko-windows.spec').read_text(encoding='utf8'))

    def test_v2_schema_and_main_characters(self):
        char_zip = io.BytesIO()
        png = self.folder / 'idle.png'
        with zipfile.ZipFile(char_zip, 'w') as archive:
            archive.write(png, 'avatar.png')
            archive.writestr('manifest.json', json.dumps({
                'format': 'umeko-character', 'version': 1,
                'id': 'community-hero', 'name': '社区主角',
                'assets': {'picker': 'avatar.png', 'avatarSmile': 'avatar.png'},
                'lines': {'greeting': '你好！'},
            }))
        char_bytes = char_zip.getvalue()
        v2 = {
            'format': 'umeko-desktop-pets-catalog',
            'version': 2,
            'repository': {'id': 'intranet', 'name': '内网皮肤仓库'},
            'categories': [{'id': 'memes', 'name': '网络热梗', 'englishName': 'Memes'}],
            'collections': [{'id': 'internet-memes', 'category': 'memes', 'name': '抽象热梗'}],
            'pets': [{
                **self.row,
                'category': 'memes',
                'collection': 'internet-memes',
                'skinFormat': 'v2',
                'format': 'live2d',
                'tags': ['Live2D', '热梗'],
            }],
            'mainCharacters': [{
                'id': 'community-hero',
                'kind': 'character',
                'name': '社区主角',
                'englishName': 'Community Hero',
                'category': 'memes',
                'collection': 'internet-memes',
                'tags': ['原创'],
                'version': '1.0.0',
                'description': '社区贡献的主角色',
                'preview': 'preview/main-characters/community-hero.png',
                'download': 'dist/main-characters/community-hero.zip',
                'bytes': len(char_bytes),
                'sha256': hashlib.sha256(char_bytes).hexdigest(),
            }],
        }
        parsed = pc.validate_v2(v2)
        self.assertEqual(parsed['pets'][0]['skinFormat'], 'v2')
        self.assertEqual(parsed['pets'][0]['collection'], 'internet-memes')
        self.assertEqual(parsed['mainCharacters'][0]['id'], 'community-hero')
        self.assertEqual(parsed['repository']['name'], '内网皮肤仓库')
        # Built-in main character ID must be rejected
        bad_char = dict(v2['mainCharacters'][0], id='yanami')
        with self.assertRaises(ValueError):
            pc.validate_v2({**v2, 'mainCharacters': [bad_char]})

    def test_custom_git_skin_repository_switch_and_persist(self):
        v2 = {
            'format': 'umeko-desktop-pets-catalog',
            'version': 2,
            'repository': {'name': '研发内网皮肤源'},
            'categories': [{'id': 'memes', 'name': '网络热梗'}],
            'collections': [{'id': 'internet-memes', 'category': 'memes', 'name': '抽象热梗'}],
            'pets': [{**self.row, 'category': 'memes', 'collection': 'internet-memes', 'skinFormat': 'v2'}],
            'mainCharacters': [],
        }

        def fake_git_fetch(source, requests, **_kwargs):
            fetched = set()
            for rel, (dest, _limit) in requests.items():
                dest.parent.mkdir(parents=True, exist_ok=True)
                if rel == 'catalog.json':
                    dest.write_text(json.dumps(v2), encoding='utf-8')
                elif rel.endswith('.png'):
                    dest.write_bytes((self.folder / 'idle.png').read_bytes())
                else:
                    dest.write_bytes(self.package)
                fetched.add(rel)
            return 'a' * 40, fetched

        with patch.object(pc, 'fetch_skin_repo_files', side_effect=fake_git_fetch):
            spec, parsed = self.catalog.add_repository('https://git.corp.internal/team/umeko-skins.git#main', '', self.cancel)
            self.assertEqual(spec['transport'], 'git')
            self.assertEqual(spec['name'], '研发内网皮肤源')
            self.assertEqual(self.catalog.active_repository()['id'], spec['id'])
            # Batch preview fetch works in one sparse-checkout call
            previews = self.catalog.fetch_previews_batch(parsed['pets'], self.cancel, spec['id'])
            self.assertTrue(previews['pet:pup'].startswith('file:///'))
            # Reloading Catalog preserves repositories and activeRepoId
            reloaded = pc.Catalog(ROOT, self.folder, self.folder)
            self.assertEqual(reloaded.active_repository()['id'], spec['id'])
            self.assertEqual(len(reloaded.repositories()), 2)
            # Removing official is blocked; removing custom switches back to official
            with self.assertRaises(ValueError):
                reloaded.remove_repository('official')
            active = reloaded.remove_repository(spec['id'])
            self.assertEqual(active['id'], 'official')

    def test_stage_main_character_zip(self):
        char_zip = io.BytesIO()
        png = self.folder / 'idle.png'
        with zipfile.ZipFile(char_zip, 'w') as archive:
            archive.write(png, 'avatar.png')
            archive.writestr('manifest.json', json.dumps({
                'format': 'umeko-character', 'version': 1,
                'id': 'star-guide', 'name': '星导',
                'assets': {'picker': 'avatar.png', 'avatarSmile': 'avatar.png'},
            }))
        char_bytes = char_zip.getvalue()
        row = {
            'id': 'star-guide', 'kind': 'character', 'name': '星导', 'category': 'original',
            'version': '1.0.0', 'description': '测试主角色',
            'preview': 'preview/main-characters/star-guide.png',
            'download': 'dist/main-characters/star-guide.zip',
            'bytes': len(char_bytes), 'sha256': hashlib.sha256(char_bytes).hexdigest(),
        }
        chars_dir = self.folder / 'characters'
        chars_dir.mkdir()

        def download(root, path, dest, limit, cancel, timeout=180):
            dest.write_bytes(char_bytes)

        with patch.object(pc, 'fetch', download):
            staged = self.catalog.stage_character(row, self.cancel, chars_dir)
            self.assertTrue(staged.is_file())
            shutil.rmtree(staged.parent, ignore_errors=True)
            with self.assertRaises(ValueError):
                self.catalog.stage_character({**row, 'sha256': '0' * 64}, self.cancel, chars_dir)
