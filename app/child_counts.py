"""Count finished tool calls in child transcripts away from the UI thread.

A session reopened after a crash can hold several children that were still
running. Their own transcripts give the calls they finished; reading them
can take a while, so the UI shows the saved counts first and applies the
counts to the affected rows when they are known.
"""
from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import QObject, Signal, Slot

from .transcripts import child_tool_uses


class ChildCounts(QObject):
    counted = Signal(object, object)

    def __init__(self, parent, apply):
        super().__init__(parent)
        self._apply = apply
        self._closed = False
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='child-counts')
        self.counted.connect(self._counted)

    def read(self, files, job):
        """Count files on the worker thread, then call apply(job, {file: count}) on this object's thread.

        The counts travel with the signal, so the result does not depend on
        the shared count cache still holding these files.
        """
        if self._closed:
            return

        def work():
            counts = {}
            for file in sorted(files):
                if self._closed:
                    return
                counts[file] = child_tool_uses(file)
            if self._closed:
                return
            try:
                self.counted.emit(job, counts)
            except RuntimeError:
                pass  # The application deleted this object while the files were read.
        self._pool.submit(work)

    def close(self):
        self._closed = True
        self._pool.shutdown(wait=False, cancel_futures=True)

    @Slot(object, object)
    def _counted(self, job, counts):
        if not self._closed:
            self._apply(job, counts)
