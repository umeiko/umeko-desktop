"""Tool path reuse is local to one display projection."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app import transcripts
from app.transcript_index import TranscriptRepository


class ProjectionPathTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.cache = {}
        lookup = patch.object(transcripts, '_remote_lookup', None)
        lookup.start()
        self.addCleanup(lookup.stop)

    def path(self, raw, cwd=None):
        return transcripts.tool_view('t', 'read', {'path': raw}, str(cwd or self.root),
                                     _path_cache=self.cache)['path']

    def test_index_reuses_across_groups_but_not_files_or_workspaces(self):
        repo = TranscriptRepository(self.root / 'cache')
        other = self.root / 'other'
        other.mkdir()
        resolve = Path.resolve
        seen = []

        def track(path, *args, **kwargs):
            if path.name == 'notes.txt':
                seen.append(str(path))
            return resolve(path, *args, **kwargs)

        with patch.object(Path, 'resolve', track):
            for index, workspace in enumerate((self.root, self.root, other)):
                file = self.root / f'{index}.jsonl'
                entries = [dict(type='session', cwd=str(workspace))]
                parent = None
                for i in range(3):
                    call = dict(type='toolCall', id=f't{i}', name='read', arguments={'path': 'notes.txt'})
                    for role, content in [('user', 'question'), ('assistant', [call])]:
                        key = f'{role}{i}'
                        entries.append(dict(type='message', id=key, parentId=parent,
                                            message=dict(role=role, content=content)))
                        parent = key
                file.write_text(''.join(json.dumps(e) + '\n' for e in entries), encoding='utf-8')
                snapshot = repo.open(file)
                self.assertEqual(snapshot.count, 6)
                for row in (1, 3, 5):
                    self.assertEqual(snapshot.row(row)['tools'][0]['path'], str(workspace / 'notes.txt'))
        self.assertEqual(seen, [str(folder / 'notes.txt') for folder in (self.root, self.root, other)])

    def test_distinct_cwds_spellings_and_absolute_paths(self):
        for folder in (self.root, self.root / 'other'):
            for raw in ('a.txt', 'A.txt', 'dir/data', r'dir\data', str(self.root / 'absolute')):
                self.assertEqual(self.path(raw, folder), str((folder / raw).resolve()))
        for i in range(300):
            self.assertEqual(self.path(f'{i}.txt'), str(self.root / f'{i}.txt'))
        self.assertLessEqual(len(self.cache), 256)

    def test_unc_is_never_memoized(self):
        # Avoid contacting a network share on Windows.
        raw = r'\\server\share\file.txt' if os.name == 'nt' else '//server/share/file.txt'
        with patch.object(Path, 'resolve', return_value=Path(raw)) as resolve:
            for _ in range(2):
                self.assertEqual(self.path(raw), str(Path(raw)))
        self.assertEqual(resolve.call_count, 2)

    def test_remote_mapping_is_looked_up_even_after_local_hit(self):
        linux = dict(platform='linux', remotePath='/src')
        windows = dict(platform='windows', remotePath=r'C:\src')
        with patch.object(transcripts, '_remote_lookup', side_effect=[None, linux, windows, None]):
            local = self.path('file.txt')
            self.assertEqual(self.path('file.txt'), '/src/file.txt')
            self.assertEqual(self.path('file.txt'), r'C:\src\file.txt')
            self.assertEqual(self.path('file.txt'), local)
        self.assertEqual(len(self.cache), 1)

    def test_failures_are_retried_and_malformed_arguments_do_not_resolve(self):
        with patch.object(Path, 'resolve', side_effect=PermissionError) as resolve:
            for args in (None, [], 1, 'bad', {'path': ['a']}, {'path': {}}, {'path': 12},
                         {'file_path': 'a\0b'}, {'filePath': 'https://example.invalid'}):
                row = transcripts.tool_view('t', 'read', args, self.root, _path_cache=self.cache)
                self.assertEqual(row['path'], '')
            resolve.assert_not_called()
            self.assertEqual(self.path('file'), '')
        self.assertFalse(self.cache)
        self.assertEqual(self.path('file'), str(self.root / 'file'))

    def test_parent_replaced_by_link_and_retargeted_within_pass(self):
        parent = self.root / 'dir'
        parent.mkdir()
        self.assertEqual(self.path('dir/file'), str(parent / 'file'))
        parent.rmdir()
        for name in ('first', 'second'):
            dest = self.root / name
            dest.mkdir()
            if os.name == 'nt':
                import _winapi
                _winapi.CreateJunction(str(dest), str(parent))
            else:
                parent.symlink_to(dest, target_is_directory=True)
            self.assertEqual(self.path('dir/file'), str(dest / 'file'))
            if os.name == 'nt':
                parent.rmdir()
            else:
                parent.unlink()

    def test_cached_path_is_discarded_when_parent_cannot_be_checked(self):
        self.assertEqual(self.path('file'), str(self.root / 'file'))
        with patch.object(os, 'lstat', side_effect=PermissionError), \
                patch.object(Path, 'resolve', side_effect=PermissionError):
            self.assertEqual(self.path('file'), '')
        self.assertFalse(self.cache)

    def test_home_is_expanded_again_when_it_changes(self):
        for name in ('first', 'second'):
            home = str(self.root / name)
            with patch.dict(os.environ, HOME=home, USERPROFILE=home):
                self.assertEqual(self.path('~/file'), str(Path(home) / 'file'))
        self.assertFalse(self.cache)
