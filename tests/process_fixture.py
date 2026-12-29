"""Temporary workspaces used by subprocess integration tests."""
import tempfile
import time


class ProcessDirectory(tempfile.TemporaryDirectory):
    def cleanup(self):
        # Windows can briefly report sharing violations or nonempty directories
        # while handles for terminated child processes are being released.
        deadline = time.monotonic() + 3
        while True:
            try:
                super().cleanup()
            except OSError as error:
                if getattr(error, 'winerror', None) not in (32, 145) or time.monotonic() >= deadline:
                    raise
                time.sleep(0.1)
            else:
                return
