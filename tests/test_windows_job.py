import functools
import importlib.util
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch


class ManagedChildrenTests(unittest.TestCase):
    def test_popen_wrapped_before_import(self):
        for wrapper in (functools.partial(subprocess.Popen), Mock()):
            with self.subTest(wrapper=wrapper):
                spec = importlib.util.find_spec("app.windows_job")
                job = importlib.util.module_from_spec(spec)
                with patch.object(subprocess, "Popen", wrapper):
                    spec.loader.exec_module(job)
                    job.assign_subprocess(Mock())
                    self.assertEqual(job.managed_children(), [])
                    if isinstance(wrapper, functools.partial):
                        self.check_registration(job)
                self.check_registration(job)

    def check_registration(self, job):
        with subprocess.Popen(
            [sys.executable, "-c", "pass"],
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ) as child:
            job.assign_subprocess(child)
            self.assertIn(child, job.managed_children())
