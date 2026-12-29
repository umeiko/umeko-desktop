"""Study image enumeration, scan limits and workspace boundaries."""

import os
from pathlib import Path
import stat
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PIL import Image

from app import study_images as images


class StudyImageScanTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.workspace = self.root / '学习 📝'
        self.reference = self.workspace / 'reference'
        self.reference.mkdir(parents=True)
        self.output = self.workspace / 'output'
        self.output.mkdir()

    def scan(self):
        return images._scan(self.workspace, {}, set(), {}, None)[0]

    def test_only_sources_resolve_and_hidden_trees_are_pruned(self):
        for name in ('.git', '.venv'):
            folder = self.reference / name
            folder.mkdir()
            Image.new('RGB', (2, 3)).save(folder / 'hidden.png')
        (self.reference / '.hidden.md').touch()
        (self.reference / 'data.json').touch()
        (self.output / 'notes').touch()
        (self.workspace / 'unrelated.png').touch()
        sources = [self.reference / name for name in ('a.Md', 'b.HTML', 'c.HtM', 'd.Pdf', 'e.JpG')]
        for path in sources:
            path.touch()
        with patch.object(Path, 'resolve', autospec=True, side_effect=Path.resolve) as resolve:
            self.assertEqual(list(images._files(self.workspace)), [*sources[:4], None, sources[4], None])
        resolved = {call.args[0] for call in resolve.call_args_list}
        self.assertEqual(resolved, {self.reference, self.output, *sources})

    def test_non_source_with_reparse_attribute_requires_full_validation(self):
        path = self.reference / 'redirect.json'
        path.touch()
        info = SimpleNamespace(st_mode=stat.S_IFREG, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
        with patch.object(Path, 'lstat', return_value=info), patch.object(images, '_local_file', return_value=False) as check:
            self.assertEqual(list(images._files(self.workspace)), [])
        check.assert_called_once_with(path, self.workspace)

    def test_limit_counts_non_sources_across_directories_in_sorted_order(self):
        self.assertEqual(images.MAX_SOURCE_FILES, 2000)
        for i in range(images.MAX_SOURCE_FILES - 2):
            (self.reference / f'{i}.json').touch()
        modules = self.reference / 'node_modules'
        modules.mkdir()
        (modules / 'package.json').touch()
        for name in ('z.png', 'a.png'):
            Image.new('RGB', (2, 3)).save(self.output / name)
        found = self.scan()
        self.assertEqual([row['sources'] for row in found.values()], [['output/a.png']])

    def test_visible_subtrees_and_mixed_case_images_keep_walk_order(self):
        expected = []
        for name in ('最后.WebP', 'node_modules/示例.JPG', 'A/图.PNG', '根图.JpG'):
            path = self.reference / name
            path.parent.mkdir(exist_ok=True)
            Image.new('RGB', (2, 3)).save(path)
            expected.append(path)
        webp, modules, first, root = expected
        self.assertEqual(list(images._files(self.workspace)), [webp, root, first, modules])
        self.assertEqual({source for row in self.scan().values() for source in row['sources']},
                         {path.relative_to(self.workspace).as_posix() for path in expected})

    def test_deep_unicode_sources_and_embedded_images(self):
        directory = self.reference.joinpath(*(['章节'] * 18))
        directory.mkdir(parents=True)
        picture = directory / '插图.PNG'
        Image.new('RGB', (3, 4)).save(picture)
        (directory / 'a.MD').write_text('![图解](插图.PNG)', encoding='utf-8')
        (directory / 'b.htm').write_text('<img src="插图.PNG">', encoding='utf-8')
        (directory / 'c.txt').write_text('ignored', encoding='utf-8')
        row, = self.scan().values()
        self.assertEqual(row['caption'], '图解')
        prefix = directory.relative_to(self.workspace).as_posix()
        self.assertEqual(row['sources'], [f'{prefix}/{name}' for name in ('a.MD', 'b.htm', '插图.PNG')])

    def test_deleted_file_and_inaccessible_directory_do_not_use_the_budget(self):
        missing = self.reference / 'gone.json'
        missing.touch()
        blocked = self.reference / 'denied'
        blocked.mkdir()
        (blocked / 'data.json').touch()
        Image.new('RGB', (2, 3)).save(self.output / 'valid.png')
        scandir = os.scandir
        lstat = Path.lstat

        def remove_before_stat(path):
            if path == missing:
                missing.unlink()
            return lstat(path)

        def deny_directory(path):
            if Path(path) == blocked:
                raise PermissionError
            return scandir(path)

        with patch.object(Path, 'lstat', remove_before_stat), patch.object(os, 'scandir', deny_directory), \
                patch.object(images, 'MAX_SOURCE_FILES', 1):
            self.assertEqual(len(self.scan()), 1)

    def check_directory_escape(self, link):
        outside = self.root / 'private'
        outside.mkdir()
        Image.new('RGB', (5, 6)).save(outside / 'private.png')
        (outside / 'private.json').touch()
        redirect = self.reference / 'redirect'
        link(outside, redirect)
        (self.reference / 'links.md').write_text('![private](redirect/private.png)', encoding='utf-8')
        with patch.object(os, 'scandir', wraps=os.scandir) as scandir:
            self.assertEqual(self.scan(), {})
        self.assertNotIn(redirect, [Path(call.args[0]) for call in scandir.call_args_list])
        self.assertEqual(list(images._files(self.workspace)), [self.reference / 'links.md'])

    @unittest.skipUnless(os.name == 'nt', 'Windows junctions')
    def test_junction_escape(self):
        import _winapi

        self.check_directory_escape(lambda target, path: _winapi.CreateJunction(str(target), str(path)))

    @unittest.skipUnless(os.name == 'nt', 'Windows junctions')
    def test_junction_cycle_is_pruned_before_descent(self):
        import _winapi

        loop = self.reference / 'loop'
        _winapi.CreateJunction(str(self.reference), str(loop))
        with patch.object(os, 'scandir', wraps=os.scandir) as scandir:
            self.assertEqual(list(images._files(self.workspace)), [])
        self.assertEqual([Path(call.args[0]) for call in scandir.call_args_list], [self.reference, self.output])

    def test_symlink_escapes_in_files_directories_and_documents(self):
        outside = self.root / 'outside.png'
        Image.new('RGB', (3, 4)).save(outside)
        try:
            (self.reference / 'alias.png').symlink_to(outside)
        except OSError as error:
            if getattr(error, 'winerror', None) == 1314:
                self.skipTest('Creating symbolic links requires Windows Developer Mode or privilege')
            raise
        (self.reference / 'alias.JPG').symlink_to(outside)
        (self.reference / 'alias.json').symlink_to(outside)
        (self.reference / 'broken.PNG').symlink_to(self.root / 'missing')
        (self.reference / 'loop.jpg').symlink_to(self.reference / 'loop.jpg')
        (self.reference / 'cycle').symlink_to(self.reference, target_is_directory=True)
        (self.output / 'links.md').write_text('![private](../reference/alias.JPG)', encoding='utf-8')
        self.assertEqual(list(images._files(self.workspace)), [self.output / 'links.md'])
        self.assertEqual(self.scan(), {})
        (self.output / 'links.md').unlink()
        (self.reference / 'broken.json').symlink_to(self.root / 'missing')
        (self.root / 'outside.md').write_text('![outside](alias.png)', encoding='utf-8')
        (self.reference / 'alias.md').symlink_to(self.root / 'outside.md')
        self.check_directory_escape(lambda target, path: path.symlink_to(target, target_is_directory=True))


if __name__ == '__main__':
    unittest.main()
