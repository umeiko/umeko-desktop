"""Bounded app-owned process and file cleanup for imported Widget packages."""
from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
from threading import Event, RLock
from time import monotonic, sleep


class ProcessTree:
    def __init__(self, process, *, track_children):
        self.exited=Event()
        self.lock=RLock()
        self.job=None
        self.exit_requested=False
        self.track_children=track_children and os.name=='nt'
        def finished(*_):
            # On unexpected worker exit, its owned Job can still have children.
            if self.track_children:self.request_exit()
            self.exited.set()
        process.finished.connect(finished)
        def error(code):
            if code==process.ProcessError.FailedToStart:self.exited.set()
        process.errorOccurred.connect(error)
        if not self.track_children:return
        def started():
            from .windows_job import scoped_job_for_pid, terminate_job
            with self.lock:
                try:
                    self.job=scoped_job_for_pid(process.processId())
                    if self.exit_requested:terminate_job(self.job,1)
                except OSError:
                    if self.exit_requested:process.kill()
        process.started.connect(started)

    def request_exit(self):
        with self.lock:
            self.exit_requested=True
            if self.job:
                from .windows_job import terminate_job
                terminate_job(self.job,1)  # This Job contains only the captured plugin worker tree.

    def done(self):
        if not self.exited.is_set():return False
        with self.lock:
            if not self.job:return True
            from .windows_job import scoped_job_active
            try:active=scoped_job_active(self.job)
            except OSError:return False
            if not active:self.close()
            return not active

    def close(self):
        with self.lock:
            if self.job:
                from .windows_job import close_handle
                close_handle(self.job);self.job=None


def clean_package(root,identifier,processes,*,timeout=6):
    deadline=monotonic()+timeout
    while not all(item.done() for item in processes):
        if monotonic()>=deadline:return False
        sleep(.05)
    if not re.fullmatch('[a-z0-9][a-z0-9-]{0,63}',identifier):return False
    original_root=Path(root)
    root=original_root.parent.resolve()/original_root.name
    if original_root.is_symlink() or root.resolve()!=root:return False
    path=root/identifier
    while True:
        try:
            # Do not follow an alias outside the owned package slot.
            if path.resolve()!=path or path.is_symlink():return False
            shutil.rmtree(path)
        except FileNotFoundError:
            if not os.path.lexists(path):return True
        except OSError:
            pass
        else:
            if not os.path.lexists(path):return True
        if monotonic()>=deadline:return False
        sleep(.09)
