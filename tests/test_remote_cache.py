"""Local copies of server files: unique temp files, locked copies, size cap, shared limits."""
from __future__ import annotations

import base64
import os
import re
import stat
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import remote_cache, workspace_executor
from app.document_preview import READ_LIMIT
from app.workspace_executor import MAX_PREVIEW_BYTES, WorkspaceExecutor, preview_limit, transfer_timeout

LINUX = {'environment': 'dev-linux', 'host': 'dev-host', 'platform': 'linux', 'remotePath': '/home/umeko-dev/app'}


def _writable(path):
    return bool(os.stat(path).st_mode & stat.S_IWRITE)


class _Server:
    def __init__(self, files, on_read=None):
        self.files, self.on_read, self.calls = files, on_read, []

    def call(self, method, params=None, *, timeout=120.0):
        params = dict(params or {})
        self.calls.append({**params, 'timeout': timeout})
        if params.get('op') == 'stat':
            data = self.files.get(params['path'])
            return {'ok': True, 'exists': data is not None, 'path': params['path'],
                    **({'isFile': True, 'isDirectory': False, 'size': len(data)} if data is not None else {})}
        if params.get('op') == 'readFile':
            if self.on_read:
                self.on_read(params)
            data = self.files[params['path']]
            offset = int(params.get('offset') or 0)
            piece = data[offset:offset + int(params['maxBytes'])]
            return {'ok': True, 'dataBase64': base64.b64encode(piece).decode(), 'size': len(data),
                    'truncated': offset + len(piece) < len(data)}
        return {'ok': False, 'error': 'unexpected'}


class CacheTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        for path in self.root.rglob('*'):
            if path.is_file():
                os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
        self.tmp.cleanup()

    def executor(self, server):
        return WorkspaceExecutor(SimpleNamespace(_remote_service=server, store=SimpleNamespace(directory=self.root)))


class ReplaceTests(CacheTestCase):
    def test_temp_names_are_unique_and_another_writers_part_file_is_untouched(self):
        target = self.root / 'copy' / 'README.md'
        target.parent.mkdir()
        self.assertNotEqual(remote_cache.temp_path(target), remote_cache.temp_path(target))
        foreign = target.with_name(target.name + '.part')  # name the old code used for every writer
        foreign.write_bytes(b'another request is writing this')
        installed = workspace_executor._replace_cache_file(target, b'mine')
        self.assertEqual(installed, target)
        self.assertEqual(target.read_bytes(), b'mine')
        self.assertEqual(foreign.read_bytes(), b'another request is writing this')
        self.assertEqual([p.name for p in target.parent.iterdir() if p.name.endswith('.part') and p != foreign], [])

    def test_parallel_writes_of_one_copy_all_install_it(self):
        import threading
        target = self.root / 'open' / 'report.pdf'
        results, errors = [], []

        def write(index):
            try:
                for _ in range(20):
                    results.append(workspace_executor._replace_cache_file(target, bytes([index]) * 65536, read_only=True))
            except Exception as error:  # noqa: BLE001 - collected for the assertion
                errors.append(error)

        threads = [threading.Thread(target=write, args=(index,)) for index in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])
        self.assertEqual({path.name for path in results}, {'report.pdf'})
        self.assertEqual(sorted(p.name for p in target.parent.iterdir()), ['report.pdf'])

    def test_locked_copy_keeps_read_only_and_new_copy_is_numbered(self):
        target = self.root / 'open' / 'report.pdf'
        target.parent.mkdir()
        target.write_bytes(b'old')
        os.chmod(target, stat.S_IREAD)
        real_replace = os.replace

        def locked(src, dst):
            if Path(dst) == target:
                raise PermissionError(32, 'The process cannot access the file because it is being used by another process')
            return real_replace(src, dst)

        with mock.patch.object(remote_cache.os, 'replace', side_effect=locked):
            installed = workspace_executor._replace_cache_file(target, b'new', read_only=True)
        self.assertEqual(installed.name, 'report (2).pdf')
        self.assertEqual(installed.read_bytes(), b'new')
        self.assertFalse(_writable(installed))
        self.assertEqual(target.read_bytes(), b'old')
        self.assertFalse(_writable(target))
        self.assertEqual([p for p in target.parent.iterdir() if p.name.endswith('.part')], [])

    @unittest.skipUnless(os.name == 'nt', 'Windows refuses to replace a file another handle holds open')
    def test_really_open_copy_on_windows(self):
        target = self.root / 'open' / 'report.pdf'
        target.parent.mkdir()
        target.write_bytes(b'old')
        os.chmod(target, stat.S_IREAD)
        with open(target, 'rb'):
            installed = workspace_executor._replace_cache_file(target, b'new', read_only=True)
        self.assertEqual(installed.name, 'report (2).pdf')
        self.assertEqual(target.read_bytes(), b'old')
        self.assertFalse(_writable(target))


class DownloadTests(CacheTestCase):
    def test_download_streams_each_chunk_to_disk(self):
        data = bytes(range(256)) * 64  # 16 KiB
        seen = []

        def on_read(params):
            # Before each further chunk, the earlier chunks are already on disk.
            parts = list((self.root / 'cache' / 'remote-previews' / 'open').rglob('*.part'))
            seen.append(sum(p.stat().st_size for p in parts))

        server = _Server({'/srv/big.bin': data}, on_read)
        with mock.patch.object(workspace_executor, 'DOWNLOAD_CHUNK_BYTES', 4096):
            result = self.executor(server).download_server_file(LINUX, '/srv/big.bin')
        self.assertTrue(result['ok'], result)
        self.assertEqual(seen, [0, 4096, 8192, 12288])
        self.assertEqual(Path(result['localPath']).read_bytes(), data)
        self.assertEqual(list((self.root / 'cache').rglob('*.part')), [])

    def test_failed_download_leaves_no_part_file(self):
        def on_read(params):
            if params.get('offset'):
                raise ConnectionError('lost')

        server = _Server({'/srv/big.bin': b'x' * 9000}, on_read)
        with mock.patch.object(workspace_executor, 'DOWNLOAD_CHUNK_BYTES', 4096):
            with self.assertRaises(ConnectionError):
                self.executor(server).download_server_file(LINUX, '/srv/big.bin')
        self.assertEqual(list((self.root / 'cache').rglob('*.part')), [])

    def test_too_large_file_is_refused_before_any_data_is_read(self):
        server = _Server({'/srv/huge.iso': b'x' * 5000})
        with mock.patch.object(workspace_executor, 'DOWNLOAD_CHUNK_BYTES', 1024):
            result = self.executor(server).download_server_file(LINUX, '/srv/huge.iso', max_total=4096)
        self.assertEqual((result['ok'], result.get('tooLarge'), result.get('size')), (False, True, 5000))
        self.assertEqual([call['op'] for call in server.calls], ['stat'])
        self.assertEqual(list((self.root / 'cache').rglob('*.part')), [])

    def test_missing_server_file_reads_nothing(self):
        server = _Server({})
        result = self.executor(server).download_server_file(LINUX, '/srv/gone.bin')
        self.assertEqual((result['ok'], result.get('missing')), (False, True))
        self.assertEqual([call['op'] for call in server.calls], ['stat'])

    def test_second_request_for_same_file_joins_the_running_download(self):
        import threading
        data = b'y' * 9000
        executor = None
        follower_result = {}
        follower_waiting = threading.Event()

        class _Waiting(threading.Event):
            def wait(self, timeout=None):
                follower_waiting.set()
                return super().wait(timeout)

        def follower():
            follower_result.update(executor.download_server_file(LINUX, '/srv/big.bin'))

        started = []

        def on_read(params):
            if started:
                return
            started.append(True)
            thread = threading.Thread(target=follower)
            flights = getattr(executor, '_downloads', None)
            if flights is not None:
                (flight,) = flights.values()
                flight.done = _Waiting()
                thread.start()
                self.assertTrue(follower_waiting.wait(10))
            else:  # code without joining: the second request runs its own transfer
                thread.start()
                thread.join(10)
            started.append(thread)

        server = _Server({'/srv/big.bin': data}, on_read)
        executor = self.executor(server)
        with mock.patch.object(workspace_executor, 'DOWNLOAD_CHUNK_BYTES', 4096):
            first = executor.download_server_file(LINUX, '/srv/big.bin')
            started[-1].join(10)
        self.assertTrue(first['ok'], first)
        self.assertEqual(follower_result.get('localPath'), first['localPath'])
        # One transfer: one stat and three 4 KiB reads, not two of each.
        self.assertEqual([(call['op'], call.get('offset')) for call in server.calls],
                         [('stat', None), ('readFile', 0), ('readFile', 4096), ('readFile', 8192)])
        self.assertEqual(executor._downloads, {})

    def test_failed_download_is_reported_to_waiting_request_and_not_reused(self):
        server = _Server({'/srv/a.bin': b'1234'})
        executor = self.executor(server)
        with mock.patch.object(server, 'call', side_effect=ConnectionError('lost')):
            with self.assertRaises(ConnectionError):
                executor.download_server_file(LINUX, '/srv/a.bin')
        self.assertEqual(executor._downloads, {})
        self.assertTrue(executor.download_server_file(LINUX, '/srv/a.bin')['ok'])


class TrimTests(CacheTestCase):
    def make(self, name, size, age):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'x' * size)
        stamp = time.time() - age
        os.utime(path, (stamp, stamp))
        return path

    def test_oldest_first_and_protected_files_kept(self):
        oldest = self.make('a/old.txt', 400, 9000)
        in_use = self.make('b/in-use.txt', 400, 8000)
        older = self.make('c/older.txt', 400, 7000)
        fresh = self.make('d/fresh.txt', 400, 10)  # may still be written
        remote_cache.mark_in_use(in_use)
        removed = remote_cache.trim(self.root, limit=900)
        self.assertEqual(removed, [oldest, older])
        self.assertTrue(in_use.exists() and fresh.exists())
        self.assertFalse((self.root / 'a').exists())  # emptied folders go too

    def test_released_copy_can_be_trimmed(self):
        copy = self.make('x/shown.md', 500, 9000)
        remote_cache.mark_in_use(copy)
        remote_cache.mark_in_use(copy)  # shown in two places
        self.assertEqual(remote_cache.trim(self.root, limit=0), [])
        remote_cache.release(copy)
        self.assertEqual(remote_cache.trim(self.root, limit=0), [])
        remote_cache.release(copy)
        self.assertFalse(remote_cache.in_use(copy))
        self.assertEqual(remote_cache.trim(self.root, limit=0, now=time.time() + 3600), [copy])

    def test_least_recently_used_copy_goes_first(self):
        older_but_used = self.make('a/report.md', 400, 9000)
        newer_unused = self.make('b/notes.md', 400, 8000)
        remote_cache.touch(older_but_used)  # handed out again just now
        later = time.time() + 3600  # both are past the recent-write guard
        self.assertEqual(remote_cache.trim(self.root, limit=500, now=later), [newer_unused])
        self.assertTrue(older_but_used.exists())

    def test_handed_out_copy_is_not_kept_for_the_whole_run(self):
        server = _Server({'/srv/a.md': b'# a'})
        result = self.executor(server).preview_server_file(LINUX, '/srv/a.md')
        copy = Path(result['localPath'])
        self.assertFalse(remote_cache.in_use(copy))
        self.assertEqual(remote_cache.trim(self.root, limit=0), [])  # just used
        self.assertEqual(remote_cache.trim(self.root, limit=0, now=time.time() + 3600), [copy])

    def test_trim_takes_the_install_lock(self):
        real = remote_cache._install_lock
        entered = []

        class _Recording:
            def __enter__(self):
                real.acquire()
                entered.append(True)

            def __exit__(self, *exc):
                real.release()

        self.make('a/x.md', 10, 9000)
        with mock.patch.object(remote_cache, '_install_lock', _Recording()):
            remote_cache.trim(self.root, limit=0)
        self.assertEqual(entered, [True])

    def test_trim_waits_while_a_copy_is_being_installed(self):
        import threading
        target = self.root / 'open' / 'doc.pdf'
        target.parent.mkdir()
        target.write_bytes(b'old')
        stamp = time.time() - 9000
        os.utime(target, (stamp, stamp))
        os.chmod(target, stat.S_IREAD)
        real_replace = os.replace
        trims = []

        def replace(src, dst):
            # Install holds the lock now; a cleanup started here must not touch the copy.
            thread = threading.Thread(target=lambda: trims.append(remote_cache.trim(self.root, limit=0, now=time.time() + 3600)))
            thread.start()
            thread.join(0.5)
            trims.append(('during install', target.exists()))
            real_replace(src, dst)
            replace.thread = thread

        with mock.patch.object(remote_cache.os, 'replace', side_effect=replace):
            installed = workspace_executor._replace_cache_file(target, b'new', read_only=True)
        replace.thread.join(10)
        self.assertEqual(installed, target)
        self.assertEqual(trims[0], ('during install', True))

    def test_read_only_copy_can_be_trimmed(self):
        copy = self.make('open/x/doc.pdf', 500, 9000)
        os.chmod(copy, stat.S_IREAD)
        self.assertEqual(remote_cache.trim(self.root, limit=0), [copy])

    @unittest.skipUnless(os.name == 'nt', 'Windows refuses to delete a file another handle holds open')
    def test_open_file_is_not_deleted(self):
        copy = self.make('open/x/doc.pdf', 500, 9000)
        os.chmod(copy, stat.S_IREAD)
        with open(copy, 'rb'):
            self.assertEqual(remote_cache.trim(self.root, limit=0), [])
        self.assertFalse(_writable(copy))

    def test_default_cap_is_firefox_disk_cache_default(self):
        self.assertEqual(remote_cache.CACHE_LIMIT_BYTES, 256000 * 1024)

    def test_preview_trims_cache_and_keeps_new_copy(self):
        old = self.make('cache/remote-previews/0000000000000000/old.log', 2000, 9000)
        server = _Server({'/srv/new.md': b'# new'})
        with mock.patch.object(remote_cache, 'CACHE_LIMIT_BYTES', 1000):
            result = self.executor(server).preview_server_file(LINUX, '/srv/new.md')
        self.assertTrue(Path(result['localPath']).exists())
        self.assertFalse(old.exists())


class SharedLimitTests(CacheTestCase):
    def test_preview_limit_by_kind(self):
        self.assertEqual(preview_limit('server.log'), READ_LIMIT)
        self.assertEqual(preview_limit('main.py'), MAX_PREVIEW_BYTES)
        self.assertEqual(preview_limit('README.md'), MAX_PREVIEW_BYTES)
        self.assertEqual(preview_limit('index.html'), MAX_PREVIEW_BYTES)
        self.assertEqual(preview_limit('photo.png'), MAX_PREVIEW_BYTES)

    def test_html_preview_streams_the_whole_remote_document(self):
        from app import remote_previews
        path = '/srv/report.HTM'
        content = b'<!doctype html><!--' + b'x' * MAX_PREVIEW_BYTES + b'--><p>END</p>'
        server = _Server({path: content})
        result = self.executor(server).preview_server_file(LINUX, path)
        self.assertTrue(result['ok'])
        self.assertFalse(result['truncated'])
        self.assertEqual(Path(result['localPath']).read_bytes(), content)
        self.assertFalse(remote_previews.lookup(result['localPath'])['truncated'])
        self.assertTrue(any(c.get('offset', 0) > 0 for c in server.calls))

    def test_timeout_grows_with_size(self):
        self.assertEqual(transfer_timeout(0), 70.0)
        self.assertEqual(transfer_timeout(10 * 1024 * 1024), 170.0)
        self.assertGreater(transfer_timeout(8 * 1024 * 1024), 120.0)

    def test_preview_uses_shared_limit_and_timeout(self):
        server = _Server({'/var/log/app.log': b'x' * 10, '/srv/README.md': b'# r'})
        executor = self.executor(server)
        executor.preview_server_file(LINUX, '/var/log/app.log')
        executor.preview_server_file(LINUX, '/srv/README.md')
        self.assertEqual([(c['maxBytes'], c['timeout']) for c in server.calls],
                         [(READ_LIMIT, transfer_timeout(READ_LIMIT)), (MAX_PREVIEW_BYTES, transfer_timeout(MAX_PREVIEW_BYTES))])


class SharedStringsTests(unittest.TestCase):
    def test_shared_remote_file_strings_defined_once(self):
        text = (ROOT / 'app' / 'qml' / 'english.js').read_text(encoding='utf-8')
        for key in ('正在读取服务器文件…', '这是服务器文件的副本，在这里的修改不会写回服务器'):
            self.assertEqual(len(re.findall('^  "' + re.escape(key) + '":', text, re.M)), 1, key)
        # Remote file sizes are written in MiB (other features keep their own units).
        for line in text.splitlines():
            if '服务器' in line or '完整下载' in line:
                self.assertNotRegex(line, r'\d MB\b', line)


if __name__ == '__main__':
    unittest.main()
