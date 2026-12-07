"""Count finished tool calls in child transcripts away from the UI thread.

A session reopened after a crash can hold several children that were still
running. Their own transcripts give the calls they finished; reading them
can take a while, so the UI shows the saved counts first and refreshes the
affected rows when the counts are known.
"""
from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import QObject, Signal, Slot

from .transcripts import child_tool_uses


class ChildCounts(QObject):
    counted = Signal(object)

    def __init__(self, parent, apply):
        super().__init__(parent)
        self._apply = apply
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='child-counts')
        self.counted.connect(self._counted)

    def read(self, files, job):
        """Count files on the worker thread, then call apply(job) on this object's thread."""
        def work():
            for file in sorted(files):
                child_tool_uses(file)
            try:
                self.counted.emit(job)
            except RuntimeError:
                pass  # The application closed while the files were read.
        self._pool.submit(work)

    @Slot(object)
    def _counted(self, job):
        self._apply(job)
