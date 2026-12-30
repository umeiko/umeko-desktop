"""Windows Job Objects for managed desktop children and supervised commands."""
from __future__ import annotations

import contextlib
import ctypes
import functools
import io
import logging
import os
import subprocess
import tempfile
import threading
import weakref
from ctypes import wintypes as w

_log = logging.getLogger(__name__)

JOB_OBJECT_LIMIT_BREAKAWAY_OK = 0x0800
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
PROCESS_TERMINATE = 0x0001
PROCESS_SET_QUOTA = 0x0100
PROCESS_SET_INFORMATION = 0x0200
IDLE_PRIORITY_CLASS = 0x00000040
BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
ERROR_INVALID_PARAMETER = 87

_job_lock = threading.Lock()
_managed_job = None
_managed_job_unavailable = False

if os.name == "nt":
    class BasicLimits(ctypes.Structure):
        _fields_ = [("process_time", ctypes.c_longlong), ("job_time", ctypes.c_longlong),
                    ("flags", w.DWORD), ("min_working_set", ctypes.c_size_t),
                    ("max_working_set", ctypes.c_size_t), ("active_limit", w.DWORD),
                    ("affinity", ctypes.c_size_t), ("priority", w.DWORD), ("scheduling", w.DWORD)]

    class ExtendedLimits(ctypes.Structure):
        _fields_ = [("basic", BasicLimits), ("io_counters", ctypes.c_ulonglong * 6),
                    ("memory", ctypes.c_size_t * 4)]

    def api(name, result, *arguments):
        function = getattr(ctypes.WinDLL("kernel32", use_last_error=True), name)
        function.restype, function.argtypes = result, arguments
        return function

    handle, pointer, dword, boolean = w.HANDLE, ctypes.c_void_p, w.DWORD, w.BOOL
    create_job = api("CreateJobObjectW", handle, pointer, w.LPCWSTR)
    set_job = api("SetInformationJobObject", boolean, handle, ctypes.c_int, pointer, dword)
    close_handle = api("CloseHandle", boolean, handle)
    assign_job = api("AssignProcessToJobObject", boolean, handle, handle)
    terminate_job = api("TerminateJobObject", boolean, handle, dword)
    query_job = api("QueryInformationJobObject", boolean, handle, ctypes.c_int, pointer, dword, pointer)

    class BasicAccounting(ctypes.Structure):
        _fields_ = [("times", ctypes.c_longlong * 4), ("page_faults", dword),
                    ("total", dword), ("active", dword), ("terminated", dword)]
    open_process = api("OpenProcess", handle, dword, boolean, dword)
    set_priority_class = api("SetPriorityClass", boolean, handle, dword)

    def expect(result):
        if not result:
            raise ctypes.WinError(ctypes.get_last_error())
        return result

    def create_kill_on_close_job(*, allow_breakaway=False):
        job = expect(create_job(None, None))
        limits = ExtendedLimits()
        limits.basic.flags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if allow_breakaway:
            limits.basic.flags |= JOB_OBJECT_LIMIT_BREAKAWAY_OK
        try:
            expect(set_job(job, JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
                           ctypes.byref(limits), ctypes.sizeof(limits)))
        except OSError:
            close_handle(job)
            raise
        return job


class DedicatedJob:
    """One companion tree. CreateJobObjectW(NULL, NULL) creates a private,
    non-inheritable handle, independent of the shared managed-child job.
    """

    def __init__(self):
        self._handle = (create_kill_on_close_job(allow_breakaway=False)
                        if os.name == "nt" else None)

    def assign_pid(self, pid):
        if os.name != "nt" or not self._handle or type(pid) is not int or not 0 < pid <= 0xffffffff:
            return False
        process = open_process(PROCESS_SET_QUOTA | PROCESS_TERMINATE, False, pid)
        if not process:
            return False
        try:
            return bool(assign_job(self._handle, process))
        finally:
            close_handle(process)

    def terminate(self):
        if os.name == "nt" and self._handle:
            expect(terminate_job(self._handle, 1))

    def active(self):
        if os.name != "nt" or not self._handle:
            return False
        info = BasicAccounting()
        # JobObjectBasicAccountingInformation includes all descendants.
        expect(query_job(self._handle, 1, ctypes.byref(info), ctypes.sizeof(info), None))
        return bool(info.active)

    def close(self):
        if os.name == "nt" and self._handle:
            close_handle(self._handle)
            self._handle = None


def _get_managed_job():
    """Return the non-inheritable Job owned by this host for managed children."""
    global _managed_job, _managed_job_unavailable
    if os.name != "nt":
        return None
    with _job_lock:
        if _managed_job is not None:
            return _managed_job
        if _managed_job_unavailable:
            return None
        try:
            # Omit SILENT_BREAKAWAY_OK so descendants of managed children
            # (plugin commands, Pi search tools, terminal shells) inherit the
            # Job. The desktop process itself is never assigned to it, so
            # user-opened external programs and handoffs stay independent.
            job = create_kill_on_close_job()
        except OSError as error:
            _managed_job_unavailable = True
            _log.warning("Windows managed-child job unavailable; falling back to standard cleanup: %s", error)
            return None
        _managed_job = job
        return job


def ensure_managed_job():
    """Initialize the managed-child Job without blocking startup on failure."""
    return _get_managed_job() is not None


def assign_process_handle(process_handle):
    """Explicitly assign a managed child process handle to the desktop Job."""
    if os.name != "nt" or not process_handle:
        return False
    job = _get_managed_job()
    if job is None:
        return False
    try:
        if assign_job(job, process_handle):
            return True
        error = ctypes.get_last_error()
        _log.warning("Could not assign managed child process to Windows job (winerror=%s)", error)
        return False
    except OSError as error:
        _log.warning("Could not assign managed child process to Windows job: %s", error)
        return False


def assign_process_id(pid):
    """Explicitly assign a managed child PID to the desktop Job."""
    if os.name != "nt" or not isinstance(pid, int) or pid <= 0:
        return False
    if _get_managed_job() is None:
        return False
    process_handle = open_process(PROCESS_SET_QUOTA | PROCESS_TERMINATE, False, pid)
    if not process_handle:
        error = ctypes.get_last_error()
        if error != ERROR_INVALID_PARAMETER:
            _log.warning("Could not open managed child PID %s for Windows job (winerror=%s)", pid, error)
        return False
    try:
        return assign_process_handle(process_handle)
    finally:
        close_handle(process_handle)


_managed_children = weakref.WeakSet()


def _popen_class():
    cls = subprocess.Popen
    while isinstance(cls, functools.partial):
        cls = cls.func
    return cls if isinstance(cls, type) else None


_popen_type = _popen_class()


def managed_children():
    return list(_managed_children)


def assign_subprocess(process):
    """Assign a managed subprocess.Popen instance to the desktop Job."""
    # A temporary wrapper may have hidden the real class during lazy import.
    popen_type = _popen_type or _popen_class()
    if popen_type is not None and isinstance(process, popen_type):
        _managed_children.add(process)
    if os.name != "nt" or process is None:
        return False
    handle_value = getattr(process, "_handle", None)
    if isinstance(handle_value, int) and handle_value:
        return assign_process_handle(int(handle_value))
    return False


def set_process_priority(pid, priority_class=IDLE_PRIORITY_CLASS):
    """Lower CPU/scheduling priority of a managed background worker process."""
    if not isinstance(pid, int) or pid <= 0:
        return False
    if os.name == "nt":
        process_handle = open_process(PROCESS_SET_INFORMATION, False, pid)
        if not process_handle:
            return False
        try:
            return bool(set_priority_class(process_handle, priority_class))
        except OSError:
            return False
        finally:
            close_handle(process_handle)
    try:
        os.setpriority(os.PRIO_PROCESS, pid, 19)
        return True
    except (AttributeError, OSError):
        return False


def manage_qprocess(process):
    """Assign a managed QProcess child as soon as Qt starts it.

    PySide6 6.10.2 does not expose QProcess.setCreateProcessArgumentsModifier,
    so assignment runs synchronously in the started signal emitted right after
    CreateProcessW, before initialization messages are written to the worker.
    """
    if os.name == "nt" and process is not None:
        ref = weakref.ref(process)

        def on_started():
            proc = ref()
            if proc is not None:
                assign_process_id(proc.processId())

        process.started.connect(on_started)
        pid = process.processId()
        if isinstance(pid, int) and pid > 0:
            assign_process_id(pid)
    return process


def manage_low_priority_qprocess(process, *, priority_class=IDLE_PRIORITY_CLASS):
    """Assign a managed QProcess child to the desktop Job and lower its priority."""
    manage_qprocess(process)
    if process is not None:
        ref = weakref.ref(process)

        def lower_priority():
            proc = ref()
            if proc is not None:
                set_process_priority(proc.processId(), priority_class)

        process.started.connect(lower_priority)
        pid = process.processId()
        if isinstance(pid, int) and pid > 0:
            set_process_priority(pid, priority_class)
    return process


def run_managed(*popenargs, input=None, capture_output=False, timeout=None, check=False, **kwargs):
    """Drop-in subprocess.run equivalent that assigns Windows children to the Job.

    On Windows, uses temporary files and ``process.wait()`` instead of anonymous
    ``subprocess.PIPE`` + ``communicate()`` so concurrent ``QProcess.start()``
    calls (which inherit open handles on Windows) cannot hold pipe write ends
    open and stall ``communicate()`` forever after the child exits.
    """
    if os.name != "nt":
        return subprocess.run(
            *popenargs, input=input, capture_output=capture_output,
            timeout=timeout, check=check, **kwargs,
        )
    if input is not None and kwargs.get("stdin") is not None:
        raise ValueError("stdin and input arguments may not both be used.")
    if capture_output and (kwargs.get("stdout") is not None or kwargs.get("stderr") is not None):
        raise ValueError("stdout and stderr arguments may not be used with capture_output.")

    encoding = kwargs.get("encoding")
    errors = kwargs.get("errors")
    text_mode = bool(
        encoding
        or errors
        or kwargs.get("text")
        or kwargs.get("universal_newlines")
    )
    capture_stdout = capture_output or kwargs.get("stdout") == subprocess.PIPE
    capture_stderr = capture_output or kwargs.get("stderr") == subprocess.PIPE

    def _read_capture(tmp, *, timeout_fallback=False):
        if tmp is None:
            return None
        tmp.seek(0)
        if not text_mode:
            return tmp.read()
        wrapper = io.TextIOWrapper(tmp, encoding=encoding, errors=errors)
        try:
            return wrapper.read()
        except UnicodeDecodeError:
            if not timeout_fallback:
                raise
            wrapper.detach()
            tmp.seek(0)
            fallback = io.TextIOWrapper(tmp, encoding=encoding, errors="replace")
            try:
                return fallback.read()
            finally:
                fallback.detach()
        finally:
            try:
                wrapper.detach()
            except ValueError:
                pass

    with contextlib.ExitStack() as stack:
        stdin_tmp = None
        stdout_tmp = None
        stderr_tmp = None
        if input is not None:
            stdin_tmp = stack.enter_context(tempfile.TemporaryFile())
            if text_mode:
                wrapper = io.TextIOWrapper(stdin_tmp, encoding=encoding, errors=errors)
                try:
                    wrapper.write(input)
                    wrapper.flush()
                finally:
                    wrapper.detach()
            else:
                stdin_tmp.write(input)
            stdin_tmp.flush()
            stdin_tmp.seek(0)
            kwargs["stdin"] = stdin_tmp
        elif kwargs.get("stdin") == subprocess.PIPE:
            stdin_tmp = stack.enter_context(tempfile.TemporaryFile())
            kwargs["stdin"] = stdin_tmp
        if capture_stdout:
            stdout_tmp = stack.enter_context(tempfile.TemporaryFile())
            kwargs["stdout"] = stdout_tmp
        if capture_stderr:
            stderr_tmp = stack.enter_context(tempfile.TemporaryFile())
            kwargs["stderr"] = stderr_tmp

        with subprocess.Popen(*popenargs, **kwargs) as process:
            assign_subprocess(process)
            try:
                retcode = process.wait(timeout=timeout)
            except subprocess.TimeoutExpired as exc:
                process.kill()
                process.wait()
                exc.output = _read_capture(stdout_tmp, timeout_fallback=True)
                exc.stderr = _read_capture(stderr_tmp, timeout_fallback=True)
                raise
            except BaseException:
                process.kill()
                process.wait()
                raise
        stdout = _read_capture(stdout_tmp)
        stderr = _read_capture(stderr_tmp)
    if check and retcode:
        raise subprocess.CalledProcessError(retcode, process.args, output=stdout, stderr=stderr)
    return subprocess.CompletedProcess(process.args, retcode, stdout, stderr)


def detach_subprocess(process):
    """Release an intentionally detached Popen without emitting ResourceWarning."""
    popen_type = subprocess.Popen
    if not isinstance(popen_type, type) or not isinstance(process, popen_type):
        return
    _managed_children.discard(process)
    if process.poll() is not None:
        return
    if os.name == "nt":
        handle_value = getattr(process, "_handle", None)
        if handle_value is not None and hasattr(handle_value, "Close"):
            handle_value.Close()
    # Mark the wrapper non-owning so GC does not warn or retain it in _active.
    process._child_created = False
