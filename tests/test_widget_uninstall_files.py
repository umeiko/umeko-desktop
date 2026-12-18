from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app.widget_uninstall import clean_package


class HoldingTree:
    def done(self):
        return False


class WidgetUninstallFiles(unittest.TestCase):
    def test_wait_for_worker_before_removing(self):
        with tempfile.TemporaryDirectory() as tmp:
            packages=Path(tmp)/'packages'
            (packages/'example'/'1.0.0').mkdir(parents=True)
            self.assertFalse(clean_package(packages,'example',[HoldingTree()],timeout=0))
            self.assertTrue((packages/'example').is_dir())
            self.assertTrue(clean_package(packages,'example',[]))
            self.assertTrue(clean_package(packages,'example',[]))  # Retry after interrupted registry write.

    def test_retries_lock_and_only_cleans_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp); packages=base/'packages'; own=packages/'example'
            own.mkdir(parents=True)
            sibling=packages/'other'; sibling.mkdir()
            state=base/'state'/'example';state.mkdir(parents=True)
            (state/'edition.json').write_text('preserve')
            from shutil import rmtree
            attempts=[]
            def flaky(path):
                attempts.append(path)
                if len(attempts)<3:raise PermissionError('synthetic executable lock')
                return rmtree(path)
            with patch('app.widget_uninstall.shutil.rmtree',side_effect=flaky):
                self.assertTrue(clean_package(packages,'example',[],timeout=2))
            self.assertEqual(attempts,[own.resolve()]*3)
            self.assertTrue(sibling.is_dir())
            self.assertEqual((state/'edition.json').read_text(),'preserve')

    def test_fails_closed_for_non_id_and_directory_alias(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp);packages=base/'packages';packages.mkdir()
            shared=base/'shared';shared.mkdir()
            (shared/'keep').write_text('preserve')
            self.assertFalse(clean_package(packages,'../shared',[]))
            try:(packages/'example').symlink_to(shared,target_is_directory=True)
            except (OSError, NotImplementedError):self.skipTest('symlink unavailable on this machine')
            self.assertFalse(clean_package(packages,'example',[]))
            self.assertTrue((shared/'keep').exists())
