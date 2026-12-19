from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from app.background_job_preview import resolve_job_preview


class TaskPreviewTest(unittest.TestCase):
    def test_only_the_job_path_is_resolved(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            workspace = root / "workspace"
            cwd = workspace / "build"
            cwd.mkdir(parents=True)
            decoy = workspace / "报告 样例.py"
            decoy.write_text("wrong", encoding="utf-8")
            for filename, kind in [('报告 样例.py', 'code'), ('log.txt', 'text'), ('README.md', 'markdown')]:
                path = cwd / filename
                path.write_text("expected", encoding="utf-8")
                for value in [filename, f'"./{filename}"', str(path)]:
                    self.assertEqual(resolve_job_preview(value, str(cwd), str(workspace)), (str(path.resolve()), kind))
                path.unlink()
                with self.assertRaisesRegex(ValueError, '不存在'):
                    resolve_job_preview(filename, str(cwd), str(workspace))

    def test_rejects_unsafe_or_unsupported_targets(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            workspace = root / "workspace"
            workspace.mkdir()
            outside = root / "outside.py"
            outside.touch()
            for raw in [str(outside), "../outside.py", "//host/share/report.py",
                        r"\\host\share\report.py", "file:///etc/secret.txt",
                        "report.txt:ads.py", "<b>report.py", "a\nb.py", "page.html"]:
                with self.subTest(raw=raw), self.assertRaises(ValueError):
                    resolve_job_preview(raw, str(workspace), str(workspace))
            try:
                (workspace / "escape.py").symlink_to(outside)
            except OSError:  # Windows dev mode/privileges may not allow symlinks.
                return
            with self.assertRaisesRegex(ValueError, "仅支持"):
                resolve_job_preview("escape.py", str(workspace), str(workspace))
