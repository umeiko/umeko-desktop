"""Run local shells in individual Windows Jobs and report their cleanup."""

import base64
import ctypes
from ctypes import wintypes as w
import json
import msvcrt
import os
import queue
import subprocess
import sys
import threading
import time
from contextlib import ExitStack

from .update_windows import _open_inherited_stream
from .windows_job import api, boolean, close_handle, create_kill_on_close_job, dword, expect, handle, pointer


class ProcessInfo(ctypes.Structure):
    _fields_ = [("process", w.HANDLE), ("thread", w.HANDLE), ("pid", w.DWORD), ("tid", w.DWORD)]


class StartupInfoEx(ctypes.Structure):
    _fields_ = [("size", w.DWORD), ("reserved", w.LPWSTR), ("desktop", w.LPWSTR), ("title", w.LPWSTR),
                ("position_and_size", w.DWORD * 7), ("flags", w.DWORD), ("show_window", w.WORD),
                ("reserved_size", w.WORD), ("reserved_data", ctypes.c_void_p),
                ("stdin", w.HANDLE), ("stdout", w.HANDLE), ("stderr", w.HANDLE),
                ("attributes", ctypes.c_void_p)]


query_job = api("QueryInformationJobObject", boolean, handle, ctypes.c_int, pointer, dword, pointer)
terminate_job = api("TerminateJobObject", boolean, handle, ctypes.c_uint)
init_attributes = api("InitializeProcThreadAttributeList", boolean, pointer, dword, dword, pointer)
update_attribute = api("UpdateProcThreadAttribute", boolean, pointer, dword, ctypes.c_size_t,
                       pointer, ctypes.c_size_t, pointer, pointer)
delete_attributes = api("DeleteProcThreadAttributeList", None, pointer)
create_process = api("CreateProcessW", boolean, w.LPCWSTR, w.LPWSTR, pointer, pointer, boolean,
                     dword, pointer, w.LPCWSTR, pointer, pointer)
wait_process = api("WaitForSingleObject", dword, handle, dword)
exit_code = api("GetExitCodeProcess", boolean, handle, pointer)


def launch(request, job, stdin, stdout, stderr=None, env=None):
    stderr = stdout if stderr is None else stderr
    size = ctypes.c_size_t()
    init_attributes(None, 2, 0, ctypes.byref(size))
    attributes = ctypes.create_string_buffer(size.value)
    expect(init_attributes(attributes, 2, 0, ctypes.byref(size)))
    try:
        # Assign the job at creation, before Bash can start any descendants.
        jobs = (handle * 1)(job)
        inherited = tuple(dict.fromkeys((stdin, stdout, stderr)))
        handles = (handle * len(inherited))(*inherited)
        expect(update_attribute(attributes, 0, 0x0002000D, jobs, ctypes.sizeof(jobs), None, None))
        expect(update_attribute(attributes, 0, 0x00020002, handles, ctypes.sizeof(handles), None, None))
        startup = StartupInfoEx()
        startup.size = ctypes.sizeof(startup)
        startup.flags = 0x100  # STARTF_USESTDHANDLES
        startup.stdin, startup.stdout, startup.stderr = stdin, stdout, stderr
        startup.attributes = ctypes.addressof(attributes)
        info = ProcessInfo()
        args = ctypes.create_unicode_buffer(subprocess.list2cmdline(request["args"]))
        flags = subprocess.CREATE_NO_WINDOW | 0x00080000  # EXTENDED_STARTUPINFO_PRESENT
        if env is not None:
            flags |= 0x00000400  # CREATE_UNICODE_ENVIRONMENT
        expect(create_process(request["args"][0], args, None, None, True, flags,
                              env, request["cwd"], ctypes.byref(startup), ctypes.byref(info)))
        close_handle(info.thread)
        return info
    finally:
        delete_attributes(attributes)


def members(job):
    capacity = 16
    while True:
        class PidList(ctypes.Structure):
            _fields_ = [("assigned", dword), ("size", dword), ("pids", ctypes.c_size_t * capacity)]

        result = PidList()
        if query_job(job, 3, ctypes.byref(result), ctypes.sizeof(result), None):
            return list(result.pids[:result.size])
        if ctypes.get_last_error() != 234:  # ERROR_MORE_DATA
            raise ctypes.WinError(ctypes.get_last_error())
        capacity = max(result.assigned, capacity * 2)


def cleanup(job):
    remaining = members(job)
    if not remaining:
        return {"cleanup": "done", "remaining": []}
    if not terminate_job(job, 1):
        remaining = members(job)
        return {"cleanup": "failed" if remaining else "done", "remaining": remaining}
    deadline = time.monotonic() + 1.0
    while remaining and time.monotonic() < deadline:
        time.sleep(0.01)
        remaining = members(job)
    return {"cleanup": "timed_out" if remaining else "done", "remaining": remaining}


def supervise(request, job, cancelled, emit, stack):
    read_fd, write_fd = os.pipe()
    try:
        with open(os.devnull, "rb") as stdin:
            os.set_inheritable(stdin.fileno(), True)
            os.set_inheritable(write_fd, True)
            if cancelled.is_set():
                os.close(read_fd)
                return {"exitCode": 1, "cleanup": "done", "remaining": []}
            info = launch(request, job, msvcrt.get_osfhandle(stdin.fileno()), msvcrt.get_osfhandle(write_fd))
    except BaseException:
        os.close(read_fd)
        raise
    finally:
        os.close(write_fd)
    stack.callback(close_handle, info.process)
    emit({"pid": info.pid, "ppid": os.getpid()})
    output = queue.Queue(maxsize=16)

    def read_output():
        try:
            while data := os.read(read_fd, 8192):
                output.put(base64.b64encode(data).decode("ascii"))
        except OSError:
            pass
        finally:
            os.close(read_fd)
            output.put(None)

    threading.Thread(target=read_output, daemon=True).start()
    eof = False
    while not cancelled.is_set():
        if eof:
            wait = wait_process(info.process, 25)
            if wait == 0:
                break
            if wait == 0xFFFFFFFF:
                raise ctypes.WinError(ctypes.get_last_error())
        else:
            try:
                data = output.get(timeout=0.025)
            except queue.Empty:
                continue
            eof = data is None
            if not eof:
                emit({"output": data})
    code = dword(1)
    if not cancelled.is_set():
        expect(exit_code(info.process, ctypes.byref(code)))
    return {"exitCode": code.value, **cleanup(job)}


def open_session(request, job, cancelled, stack, env=None):
    write_fd = None
    if request.get("stdinOpen") is True:
        read_fd, write_fd = os.pipe()
        if env is None:
            stack.callback(os.close, write_fd)
    else:
        # Codex rust-v0.172.0, codex-rs/core/src/spawn.rs uses a null
        # device for ordinary commands (including ripgrep with no path).
        read_fd = os.open(os.devnull, os.O_RDONLY | os.O_BINARY)
    try:
        with open(request["stdoutPath"], "wb") as stdout, open(request["stderrPath"], "wb") as stderr:
            for fd in (read_fd, stdout.fileno(), stderr.fileno()):
                os.set_inheritable(fd, True)
            if cancelled.is_set():
                return None, write_fd
            info = launch(request, job, msvcrt.get_osfhandle(read_fd),
                          msvcrt.get_osfhandle(stdout.fileno()), msvcrt.get_osfhandle(stderr.fileno()), env)
            stack.callback(close_handle, info.process)
    except BaseException:
        if write_fd is not None and env is not None:
            os.close(write_fd)
        raise
    finally:
        os.close(read_fd)
    return info, write_fd


def drain_input(fd, cancelled, incoming, emit):
    while not cancelled.is_set():
        try:
            message = incoming.get(timeout=0.1)
        except queue.Empty:
            continue
        reply = {"writeId": message["writeId"]}
        try:
            pending = memoryview(message["input"].encode("utf-8"))
            while pending:
                pending = pending[os.write(fd, pending):]
        except OSError:
            reply["error"] = "Standard input is closed for this command."
        emit(reply)


def wait_session(info, cancelled):
    code = dword(1)
    while not cancelled.is_set():
        wait = wait_process(info.process, 25)
        if wait == 0:
            expect(exit_code(info.process, ctypes.byref(code)))
            break
        if wait == 0xFFFFFFFF:
            raise ctypes.WinError(ctypes.get_last_error())
    return code.value


def supervise_session(request, job, cancelled, incoming, emit, stack):
    info, write_fd = open_session(request, job, cancelled, stack)
    if info is None:
        return {"exitCode": 1, "cleanup": "done", "remaining": []}
    emit({"pid": info.pid, "ppid": os.getpid()})
    writer = None
    if write_fd is not None:
        writer = threading.Thread(target=drain_input, args=(write_fd, cancelled, incoming, emit), daemon=True)
        writer.start()
    code = wait_session(info, cancelled)
    cancelled.set()
    result = cleanup(job)
    if writer is not None:
        writer.join(timeout=0.15)
    return {"exitCode": code, **result}


def control_streams():
    # Windowed PyInstaller executables have no Python standard streams even
    # when their parent redirected the Win32 standard handles.
    control = sys.stdin or _open_inherited_stream(-10, "r")
    if sys.stdin is not None:
        # Node writes UTF-8 JSON; source runs must not use the system code page.
        control.reconfigure(encoding="utf-8")
    replies = sys.stdout or _open_inherited_stream(-11, "w")

    reply_lock = threading.Lock()

    def emit(value):
        with reply_lock:
            print(json.dumps(value, ensure_ascii=True), file=replies, flush=True)

    return control, emit


def main():
    control, emit = control_streams()
    try:
        request = json.loads(control.readline())
        cancelled = threading.Event()
        incoming = queue.Queue(maxsize=8)

        def listen():
            try:
                for line in control:
                    if line.strip() == "stop":
                        break
                    message = json.loads(line)
                    if request.get("stdinOpen") is not True:
                        emit({"writeId": message["writeId"], "error": "Standard input is closed for this command."})
                        continue
                    try:
                        incoming.put_nowait(message)
                    except queue.Full:
                        emit({"writeId": message["writeId"], "error": "Command input queue is full"})
            finally:
                cancelled.set()

        threading.Thread(target=listen, daemon=True).start()
        with ExitStack() as stack:
            job = create_kill_on_close_job()
            stack.callback(close_handle, job)
            try:
                if "stdoutPath" in request:
                    result = supervise_session(request, job, cancelled, incoming, emit, stack)
                else:
                    result = supervise(request, job, cancelled, emit, stack)
            except OSError as error:
                result = {"exitCode": 1, "error": getattr(error, "winerror", None), **cleanup(job)}
        emit(result)
        return 0
    except (OSError, ValueError, KeyError):
        # No command, paths, or output are part of cleanup diagnostics.
        emit({"exitCode": 1, "cleanup": "failed", "remaining": None})
        return 1

def environment_block(env):
    # CreateProcessW requires a case-insensitively sorted, double-NUL block.
    pairs = [f"{key}={value}" for key, value in sorted(env.items(), key=lambda item: item[0].upper())
             if key.upper() != "PYINSTALLER_RESET_ENVIRONMENT"]
    block = ("\0".join(pairs) + "\0\0").encode("utf-16-le")
    return ctypes.create_string_buffer(block, len(block))


class ResidentCommand:
    def __init__(self, request, emit, finished):
        self.request = request
        self.emit = emit
        self.finished = finished
        self.cancelled = threading.Event()
        self.incoming = queue.Queue(maxsize=8)
        self.thread = threading.Thread(target=self.run, daemon=True)

    def write(self, message):
        reply = {"type": "write_ack", "writeId": message["writeId"]}
        if self.request.get("stdinOpen") is not True or self.cancelled.is_set():
            self.emit({**reply, "error": "Standard input is closed for this command."})
            return
        try:
            self.incoming.put_nowait(message)
        except queue.Full:
            self.emit({**reply, "error": "Command input queue is full"})

    def write_input(self, fd):
        try:
            drain_input(fd, self.cancelled, self.incoming, lambda reply: self.emit({"type": "write_ack", **reply}))
        finally:
            os.close(fd)

    def run(self):
        code = 1
        result = {"cleanup": "failed", "remaining": None}
        writer = None
        write_fd = None
        try:
            with ExitStack() as stack:
                job = create_kill_on_close_job()
                stack.callback(close_handle, job)
                try:
                    env = environment_block(self.request["env"])
                    info, write_fd = open_session(self.request, job, self.cancelled, stack, env)
                    if info is not None:
                        self.emit({"type": "ready", "pid": info.pid, "ppid": os.getpid()})
                        if write_fd is not None:
                            writer = threading.Thread(target=self.write_input, args=(write_fd,), daemon=True)
                            writer.start()
                            write_fd = None  # The writer owns its descriptor.
                        code = wait_session(info, self.cancelled)
                    self.cancelled.set()
                    result = cleanup(job)
                except (OSError, ValueError) as error:
                    result = {**cleanup(job), "error": resident_error(error)}
        except (OSError, ValueError) as error:
            result["error"] = resident_error(error)
        finally:
            # The job closes before the writer is joined so a full stdin pipe
            # unblocks even when a descendant still held its read handle.
            self.cancelled.set()
            try:
                if write_fd is not None:
                    os.close(write_fd)
                elif writer is not None:
                    writer.join(timeout=0.15)
            finally:
                self.finished({"type": "exit", "exitCode": code, **result})


def resident_error(error):
    # Report invalid arguments without exposing executable paths or environment values.
    if isinstance(error, UnicodeError):
        return error.reason
    if isinstance(error, ValueError):
        return str(error)
    return getattr(error, "winerror", None) or error.errno


_MAX_CONTROL_LINE = 2 * 1024 * 1024


def resident_main():
    control, emit = control_streams()
    active = {}
    lock = threading.Lock()

    def finish(cmd_id, value):
        with lock:
            active.pop(cmd_id)
            emit({"cmdId": cmd_id, **value})

    try:
        emit({"type": "host_ready", "pid": os.getpid()})
        while raw := control.readline(_MAX_CONTROL_LINE + 1):
            if not raw.endswith("\n") or len(raw.encode("utf-8")) > _MAX_CONTROL_LINE:
                raise ValueError("Invalid command host control line")
            message = json.loads(raw)
            kind = message["type"]
            if kind == "shutdown":
                break
            cmd_id = message["cmdId"]
            with lock:
                command = active.get(cmd_id)
                if kind == "launch":
                    if command is not None:
                        raise ValueError("Duplicate command ID")
                    command = ResidentCommand(message, lambda value, key=cmd_id: emit({"cmdId": key, **value}),
                                              lambda value, key=cmd_id: finish(key, value))
                    command.thread.start()
                    active[cmd_id] = command
                elif kind == "write":
                    if command is None:
                        emit({"cmdId": cmd_id, "type": "write_ack", "writeId": message["writeId"],
                              "error": "Standard input is closed for this command."})
                    else:
                        command.write(message)
                elif kind == "stop":
                    if command is not None:
                        command.cancelled.set()
                else:
                    raise ValueError("Unknown command host request")
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        try:
            emit({"type": "error", "error": "Windows 命令宿主控制连接异常。"})
        except OSError:
            pass
        return 1
    finally:
        with lock:
            commands = list(active.values())
        for command in commands:
            command.cancelled.set()
        deadline = time.monotonic() + 0.65
        for command in commands:
            command.thread.join(timeout=max(0, deadline - time.monotonic()))
    return 0
