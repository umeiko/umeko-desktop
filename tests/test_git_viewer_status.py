"""Exercise the Git viewer through its SDK and disposable working trees."""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / 'umeko-plugins/git-viewer'
sys.path.insert(0, str(ROOT / 'plugin-runtime'))
from umeko_plugin_sdk import Context

spec = importlib.util.spec_from_file_location('git_status_plugin', PACKAGE / 'scripts/plugin.py')
viewer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(viewer)


class GitStatusTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / '中文 repo'
        self.root.mkdir()
        self.git('init', '-q', '-b', 'main')

    def git(self, *args):
        return subprocess.check_output(
            ['git', '-C', self.root, '-c', 'user.name=Fixture', '-c', 'user.email=test@example.invalid',
             '-c', 'commit.gpgsign=false', '-c', 'core.hooksPath=' + os.devnull, *args],
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        ).decode('utf-8').strip()

    def plugin(self, workspace=None):
        ctx = Context(PACKAGE, self.root.parent, {}, {'workspace': str(workspace or self.root)},
                      ['git.read', 'workspace.read', 'process.execute'], {'git': {'system': 'git'}})
        self.addCleanup(ctx.close)
        return viewer.create_plugin(ctx)

    def test_empty_then_unborn_with_untracked_file(self):
        plugin = self.plugin()
        status = plugin.handle('status', {})
        self.assertTrue(status['repository'])
        self.assertEqual(status['branch'], 'main')
        self.assertEqual(status['entries'], [])
        (self.root / '新 文件.txt').touch()
        self.assertEqual(plugin.handle('status', {})['entries'][0]['path'], '新 文件.txt')

    def test_non_repository(self):
        self.assertEqual(self.plugin(self.root.parent).handle('status', {}), {
            'repository': False, 'branch': '', 'entries': [], 'truncated': False,
        })

    def test_detached_uses_git_short_name(self):
        self.git('commit', '--allow-empty', '-qm', 'base')
        self.git('config', 'core.abbrev', '12')
        self.git('switch', '-q', '--detach')
        self.assertEqual(self.plugin().handle('status', {})['branch'], self.git('rev-parse', '--short', 'HEAD'))

    def test_ambiguous_branch_and_tag(self):
        self.git('commit', '--allow-empty', '-qm', 'base')
        self.git('tag', 'main')
        self.assertEqual(self.plugin().handle('status', {})['branch'], self.git('symbolic-ref', '--short', 'HEAD'))

    def test_subdirectory_rename_untracked_and_two_hidden_processes(self):
        folder = self.root / '子 目录'
        folder.mkdir()
        old = folder / '旧 名.txt'
        new = folder / '新 名.txt'
        old.write_text('original')
        self.git('add', '.')
        self.git('commit', '-qm', 'base')
        self.git('mv', str(old), str(new))
        new.write_text('edited')
        (folder / ' 新文件.txt').touch()
        (self.root / 'outside').touch()
        plugin = self.plugin(folder)
        with patch.object(subprocess, 'Popen', wraps=subprocess.Popen) as spawn:
            status = plugin.handle('status', {})
        self.assertEqual(spawn.call_count, 2)
        if os.name == 'nt':
            for call in spawn.call_args_list:
                self.assertTrue(call.kwargs['creationflags'] & subprocess.CREATE_NO_WINDOW)
        self.assertEqual(Path(status['root']), self.root)
        self.assertEqual([(r['group'], r['status'], r['path'], r['oldPath']) for r in status['entries']], [
            ('staged', 'R', new.name, '子 目录/旧 名.txt'),
            ('changes', 'M', new.name, '子 目录/旧 名.txt'),
            ('untracked', 'U', ' 新文件.txt', ''),
        ])
        plugin.context.config['showUntracked'] = False
        self.assertEqual(plugin.handle('status', {})['entries'], status['entries'][:2])

    def test_dirty_submodule(self):
        self.git('commit', '--allow-empty', '-qm', 'base')
        self.git('-c', 'protocol.file.allow=always', 'submodule', 'add', '-q', str(self.root), '子 模块')
        self.git('commit', '-qm', 'submodule')
        (self.root / '子 模块/new').touch()
        rows = self.plugin().handle('status', {})['entries']
        self.assertEqual([(r['path'], r['group'], r['status']) for r in rows], [('子 模块', 'changes', 'M')])

    def test_remote_subdirectory_uses_server_prefix(self):
        plugin = self.plugin()
        plugin.context.session['remoteWorkspace'] = {
            'environment': 'test', 'platform': 'linux', 'remotePath': '/repo/子 目录',
        }
        replies = {
            ('rev-parse', '--show-toplevel'): '/repo\n',
            ('rev-parse', '--show-prefix'): '子 目录/\n',
            ('symbolic-ref', '--short', '-q', 'HEAD'): 'main\n',
            ('status', '--porcelain=v1', '-z', '--untracked-files=all'): '?? outside\0 M 子 目录/a b\0',
        }

        def remote(argv, **kwargs):
            args = tuple(argv[argv.index('status'):] if 'status' in argv else argv[1:])
            return {'exitCode': 0, 'stdout': replies[args]}

        with patch.object(plugin.context, 'workspace_exec', remote):
            status = plugin.handle('status', {})
        self.assertEqual(status['root'], '/repo')
        self.assertEqual([e['path'] for e in status['entries']], ['a b'])

    def test_upstream_credentials_and_environment_are_not_exposed(self):
        self.git('commit', '--allow-empty', '-qm', 'base')
        self.git('remote', 'add', 'origin', 'https://test:fixture-only@example.invalid/repo')
        self.git('update-ref', 'refs/remotes/origin/main', 'HEAD')
        self.git('branch', '--set-upstream-to=origin/main')
        plugin = self.plugin()
        with patch.dict(os.environ, UMEKO_TEST_API_KEY='fixture-only'):
            with patch.object(subprocess, 'Popen', wraps=subprocess.Popen) as spawn:
                status = plugin.handle('status', {})
        self.assertNotIn('fixture-only', str(status))
        for call in spawn.call_args_list:
            self.assertNotIn('UMEKO_TEST_API_KEY', call.kwargs['env'])
            self.assertNotIn('fixture-only', str(call.args))

    def test_large_dirty_tree(self):
        self.git('commit', '--allow-empty', '-qm', 'base')
        for i in range(2001):
            (self.root / f'文件 {i:04d}').touch()
        status = self.plugin().handle('status', {})
        self.assertTrue(status['truncated'])
        self.assertEqual([e['path'] for e in status['entries']], [f'文件 {i:04d}' for i in range(2000)])

    def test_byte_limit_drops_partial_rename(self):
        (self.root / '原 文件').write_text('original')
        self.git('add', '.')
        self.git('commit', '-qm', 'base')
        self.git('mv', '原 文件', 'new')
        plugin = self.plugin()
        run = plugin.context.run_executable

        def limited(name, args, **kwargs):
            if 'status' in args:
                kwargs['limit'] = len(b'R  new\0') + 2
            return run(name, args, **kwargs)

        with patch.object(plugin.context, 'run_executable', limited):
            status = plugin.handle('status', {})
        self.assertTrue(status['truncated'])
        self.assertEqual(status['entries'], [])

    def test_truncated_probe_falls_back_to_separate_queries(self):
        self.git('commit', '--allow-empty', '-qm', 'base')
        plugin = self.plugin()
        run = plugin.context.run_executable

        def limited(name, args, **kwargs):
            if '--abbrev-ref' in args:
                kwargs['limit'] = len(self.root.as_posix().encode()) + 3
            return run(name, args, **kwargs)

        with patch.object(plugin.context, 'run_executable', limited):
            self.assertEqual(plugin.handle('status', {})['branch'], 'main')
