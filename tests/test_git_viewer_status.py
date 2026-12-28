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

    def test_conflict_pairs_are_single_unmerged_changes(self):
        (self.root / 'base').write_text('base')
        self.git('add', 'base')
        self.git('commit', '-qm', 'base')
        mode, oid, *_ = self.git('ls-files', '-s').split()
        # Stage 1 = ancestor, 2 = ours, 3 = theirs. No stage-zero entry exists.
        conflicts = {'DD': '1', 'AU': '2', 'UD': '12', 'UA': '3', 'DU': '13', 'AA': '23', 'UU': '123'}
        records = ''.join(f'{mode} {oid} {stage}\t{pair}.txt\n'
                          for pair, stages in conflicts.items() for stage in stages)
        subprocess.run(['git', '-C', self.root, 'update-index', '--index-info'],
                       input=records.encode(), check=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        rows = self.plugin().handle('status', {})['entries']
        self.assertCountEqual([(r['path'], r['group'], r['status']) for r in rows],
                              [(pair+'.txt', 'changes', pair) for pair in conflicts])

    def test_git_warnings_are_not_branch_names_or_porcelain_records(self):
        self.git('commit', '--allow-empty', '-qm', 'base')
        (self.root / '新 文件').touch()
        self.git('config', 'core.fsync', 'fixture-only')
        status = self.plugin().handle('status', {})
        self.assertNotIn('fixture-only', str(status))
        self.assertEqual(Path(status['root']), self.root)
        self.assertEqual(status['branch'], 'main')
        self.assertEqual([r['path'] for r in status['entries']], ['新 文件'])

    def test_literal_quotes_and_arrows_in_git_tree(self):
        # Build the old tree without checking out names forbidden by Windows.
        (self.root / 'source').write_text('original')
        self.git('add', 'source')
        mode, oid, *_ = self.git('ls-files', '-s').split()
        names = ['中 "原" -> 目标.txt', 'text -> with spaces', '尾 文件']
        records = ''.join(f'{mode} blob {oid}\t{name}\0' for name in names)
        tree = subprocess.check_output(['git', '-C', self.root, 'mktree', '-z'], input=records.encode(),
                                       creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)).decode().strip()
        self.git('update-ref', 'HEAD', self.git('commit-tree', tree, '-m', 'base'))
        rows = self.plugin().handle('status', {})['entries']
        self.assertCountEqual([r['status'] for r in rows], ['R', 'D', 'D'])
        self.assertCountEqual([r['oldPath'] if r['status'] == 'R' else r['path'] for r in rows], names)

    def test_copy_consumes_source_before_following_record(self):
        source = self.root / '原 文件'
        source.write_text('original')
        self.git('add', '.')
        self.git('commit', '-qm', 'base')
        self.git('config', 'status.renames', 'copies')
        (self.root / 'copy').write_bytes(source.read_bytes())
        source.write_text('changed')
        self.git('add', '.')
        rows = self.plugin().handle('status', {})['entries']
        self.assertEqual([(r['status'], r['path'], r['oldPath']) for r in rows],
                         [('C', 'copy', source.name), ('M', source.name, '')])

    def test_upstream_behind_ahead_and_gone(self):
        self.git('commit', '--allow-empty', '-qm', 'base')
        self.git('remote', 'add', 'origin', '.')
        self.git('switch', '-qc', 'other')
        self.git('commit', '--allow-empty', '-qm', 'upstream')
        ref = 'refs/remotes/origin/main'
        self.git('update-ref', ref, 'HEAD')
        self.git('switch', '-q', 'main')
        self.git('branch', '--set-upstream-to=origin/main')
        plugin = self.plugin()
        self.assertEqual(plugin.handle('status', {})['branch'], 'main')
        self.git('update-ref', ref, 'HEAD')
        self.git('commit', '--allow-empty', '-qm', 'ahead')
        self.assertEqual(plugin.handle('status', {})['branch'], 'main')
        self.git('update-ref', '-d', ref)
        self.assertEqual(plugin.handle('status', {})['branch'], 'main')

    def test_remote_subdirectory_uses_server_prefix(self):
        plugin = self.plugin()
        plugin.context.session['remoteWorkspace'] = {
            'environment': 'test', 'platform': 'linux', 'remotePath': '/repo/子 目录',
        }
        replies = {
            ('rev-parse', '--show-toplevel'): '/repo\n',
            ('rev-parse', '--show-prefix'): '子 目录/\n',
            ('symbolic-ref', '--short', '-q', 'HEAD'): 'main\n',
            ('status', '--porcelain=v1', '-z', '--untracked-files=all'):
                '?? outside\0 M 子 目录/a b\0R  子 目录/"新" -> 名\0子 目录/旧\n名\0?? 子 目录/a\\b\0',
        }

        def remote(argv, **kwargs):
            args = tuple(argv[argv.index('status'):] if 'status' in argv else argv[1:])
            return {'exitCode': 0, 'stdout': replies[args], 'stderr': 'warning: fixture-only\n'}

        with patch.object(plugin.context, 'workspace_exec', remote):
            status = plugin.handle('status', {})
        self.assertEqual(status['root'], '/repo')
        self.assertEqual([e['path'] for e in status['entries']], ['a b', '"新" -> 名', 'a\\b'])
        self.assertEqual(status['entries'][1]['oldPath'], '子 目录/旧\n名')

    def test_remote_discard_never_targets_a_normalized_sibling(self):
        plugin = self.plugin()
        ctx = plugin.context
        ctx.session['remoteWorkspace'] = {
            'environment': 'test', 'platform': 'linux', 'remotePath': '/repo',
        }
        ctx.permissions = set(ctx.permissions) | {'git.write'}
        with patch.object(ctx, 'workspace_stat') as stat, patch.object(ctx, 'workspace_remove') as remove:
            for path in (' a.txt', 'a.txt ', 'a\\b', '\ufeffa.txt'):
                with self.subTest(path=path), self.assertRaises(viewer.PluginError):
                    plugin.handle('discard', {'path': path, 'group': 'untracked'})
            stat.assert_not_called()
            remove.assert_not_called()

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
