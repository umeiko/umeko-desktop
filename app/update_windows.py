"""Windows updater process wait and installation-directory occupancy helper.

This module deliberately uses only the standard library, so the packaged Python
runtime can invoke it before Qt starts. The parent process handle is opened once
at startup and held until the JSON-lines session ends.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from contextlib import ExitStack
import json
import ntpath
import os
import re
import struct
import subprocess
import sys
import tempfile
import time
import uuid


SYNCHRONIZE = 0x00100000
PROCESS_TERMINATE = 0x0001
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PROCESS_VM_READ = 0x0010
WAIT_OBJECT_0 = 0
WAIT_TIMEOUT = 258
WAIT_FAILED = 0xFFFFFFFF
ERROR_ACCESS_DENIED = 5
ERROR_INVALID_PARAMETER = 87
ERROR_NO_MORE_FILES = 18
ERROR_CANCELLED = 1223
TH32CS_SNAPPROCESS = 0x00000002
SEE_MASK_NOCLOSEPROCESS = 0x00000040
SW_HIDE = 0


def _normalized_path(path: str) -> str:
    path = path.replace("/", "\\")
    if path.lower().startswith("\\\\?\\unc\\"):
        path = "\\\\" + path[8:]
    elif path.startswith("\\\\?\\") or path.startswith("\\??\\"):
        path = path[4:]
    if os.name == "nt" and path:
        try:
            path = os.path.realpath(path)
        except OSError:
            path = ntpath.abspath(path)
    return ntpath.normcase(ntpath.normpath(path))


def _within_directory(path: str, directory: str) -> bool:
    if not path:
        return False
    candidate = _normalized_path(path)
    root = _normalized_path(directory)
    return _under_root(candidate, root)


def _under_root(candidate, root):
    return candidate == root or candidate.startswith(root.rstrip("\\") + "\\")


def _read_current_directory(read_memory, peb_address: int, pointer_size: int) -> str:
    """Read only the documented-for-this-helper PEB/parameters layout."""
    pointer_format = "<Q" if pointer_size == 8 else "<I"
    params_offset, cwd_offset = (0x20, 0x38) if pointer_size == 8 else (0x10, 0x24)
    params = struct.unpack(pointer_format, read_memory(peb_address + params_offset, pointer_size))[0]
    if not params:
        return ""
    descriptor = read_memory(params + cwd_offset, 16 if pointer_size == 8 else 8)
    length, maximum_length = struct.unpack_from("<HH", descriptor)
    buffer = struct.unpack_from(pointer_format, descriptor, 8 if pointer_size == 8 else 4)[0]
    if not length:
        return ""
    if length % 2 or length > maximum_length or not buffer:
        raise OSError("Invalid process current-directory descriptor")
    return read_memory(buffer, length).decode("utf-16-le")


class _ProcessEntry(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260),
    ]


class _ProcessBasicInformation(ctypes.Structure):
    _fields_ = [
        ("Reserved1", ctypes.c_void_p), ("PebBaseAddress", ctypes.c_void_p),
        ("Reserved2", ctypes.c_void_p * 2), ("UniqueProcessId", ctypes.c_size_t),
        ("Reserved3", ctypes.c_void_p),
    ]


class _ShellExecuteInfoW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("fMask", wintypes.ULONG),
        ("hwnd", wintypes.HWND),
        ("lpVerb", wintypes.LPCWSTR),
        ("lpFile", wintypes.LPCWSTR),
        ("lpParameters", wintypes.LPCWSTR),
        ("lpDirectory", wintypes.LPCWSTR),
        ("nShow", ctypes.c_int),
        ("hInstApp", wintypes.HINSTANCE),
        ("lpIDList", ctypes.c_void_p),
        ("lpClass", wintypes.LPCWSTR),
        ("hkeyClass", wintypes.HKEY),
        ("dwHotKey", wintypes.DWORD),
        ("hIconOrMonitor", wintypes.HANDLE),
        ("hProcess", wintypes.HANDLE),
    ]


_OWNED_IMAGES = {
    "umeko.exe", "umeko-command-host.exe", "umeko-transcript-worker.exe",
    "umeko-local-capabilities.exe", "umeko-cua.exe",
}


_SCRIPT_HOSTS = re.compile(
    r"(?:node(?:js)?|pythonw?[\d.]*|pyw?|javaw?|pwsh|powershell(?:_ise)?|cmd|bash|sh|dash|zsh|ksh|fish|"
    r"cscript|wscript|perl|ruby|php|lua|dotnet|deno|bun)(?:\.exe)?"
)
_EXTERNAL_APPS = {name + ".exe" for name in (
    "chrome", "msedge", "firefox", "brave", "opera", "safari", "explorer", "code",
    "notepad", "winword", "excel", "powerpnt", "wps", "open", "rundll32",
)}


def _safe_root(directory):
    if not directory or not ntpath.isabs(directory):
        return False
    root = _normalized_path(directory)
    drive, tail = ntpath.splitdrive(root)
    system = os.environ.get("SystemRoot", "C:\\Windows")
    if any(root == _normalized_path(os.environ[key])
           for key in ("ProgramFiles", "ProgramFiles(x86)", "ProgramData") if os.environ.get(key)):
        return False
    return bool(drive and tail.strip("\\") and not _within_directory(root, system)
                and not _within_directory(system, root))


def _descendants(roots, parents, created, excluded, workers):
    found = set(roots) - excluded
    children = {}
    for pid, parent in parents.items():
        if pid in created and parent in created and created[pid] >= created[parent]:
            children.setdefault(parent, []).append(pid)
    pending = list(found)
    while pending:
        for child in children.get(pending.pop(), ()):
            if child in workers and child not in found and child not in excluded:
                found.add(child)
                pending.append(child)
    return found


class WindowsAPI:
    def __init__(self):
        if os.name != "nt":
            raise OSError("Windows update helper requires Windows")
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.shell32 = ctypes.WinDLL("shell32", use_last_error=True)
        self.ntdll = ctypes.WinDLL("ntdll")
        self.pointer_size = ctypes.sizeof(ctypes.c_void_p)
        self._bind("OpenProcess", [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD], wintypes.HANDLE)
        self._bind("GetProcessId", [wintypes.HANDLE], wintypes.DWORD)
        self._bind("GetProcessTimes", [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4, wintypes.BOOL)
        self._bind("CloseHandle", [wintypes.HANDLE], wintypes.BOOL)
        self._bind("TerminateProcess", [wintypes.HANDLE, wintypes.UINT], wintypes.BOOL)
        self._bind("WaitForSingleObject", [wintypes.HANDLE, wintypes.DWORD], wintypes.DWORD)
        self._bind("CreateToolhelp32Snapshot", [wintypes.DWORD, wintypes.DWORD], wintypes.HANDLE)
        self._bind("Process32FirstW", [wintypes.HANDLE, ctypes.POINTER(_ProcessEntry)], wintypes.BOOL)
        self._bind("Process32NextW", [wintypes.HANDLE, ctypes.POINTER(_ProcessEntry)], wintypes.BOOL)
        self._bind("QueryFullProcessImageNameW", [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)], wintypes.BOOL)
        self._bind("ReadProcessMemory", [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)], wintypes.BOOL)
        self._bind("IsWow64Process", [wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL)], wintypes.BOOL)
        self._bind("GetCurrentProcess", [], wintypes.HANDLE)
        self.shell32.IsUserAnAdmin.argtypes = []
        self.shell32.IsUserAnAdmin.restype = wintypes.BOOL
        self.shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(_ShellExecuteInfoW)]
        self.shell32.ShellExecuteExW.restype = wintypes.BOOL
        self.ntdll.NtQueryInformationProcess.argtypes = [wintypes.HANDLE, wintypes.ULONG, ctypes.c_void_p, wintypes.ULONG, ctypes.POINTER(wintypes.ULONG)]
        self.ntdll.NtQueryInformationProcess.restype = wintypes.LONG

    def _bind(self, name, arguments, result):
        function = getattr(self.kernel32, name)
        function.argtypes = arguments
        function.restype = result

    def open_parent(self, pid: int):
        handle = self.kernel32.OpenProcess(
            SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_TERMINATE, False, pid)
        if not handle and ctypes.get_last_error() == ERROR_ACCESS_DENIED:
            handle = self.kernel32.OpenProcess(SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not handle and ctypes.get_last_error() == ERROR_ACCESS_DENIED:
                handle = self.kernel32.OpenProcess(SYNCHRONIZE, False, pid)
        if handle:
            return handle
        error = ctypes.get_last_error()
        if error == ERROR_INVALID_PARAMETER:
            return None
        raise ctypes.WinError(error)

    def close(self, handle):
        if handle:
            self.kernel32.CloseHandle(handle)

    def wait(self, handle, timeout: int) -> str:
        if handle is None:
            return "exited"
        result = self.kernel32.WaitForSingleObject(handle, timeout)
        if result == WAIT_OBJECT_0:
            return "exited"
        if result == WAIT_TIMEOUT:
            return "timeout"
        if result == WAIT_FAILED:
            raise ctypes.WinError(ctypes.get_last_error())
        raise OSError(f"Unexpected process wait result: {result}")

    def _process_records(self):
        snapshot = self.kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
        if snapshot == ctypes.c_void_p(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            entry = _ProcessEntry()
            entry.dwSize = ctypes.sizeof(entry)
            available = self.kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
            while available:
                yield int(entry.th32ProcessID), int(entry.th32ParentProcessID), str(entry.szExeFile)
                available = self.kernel32.Process32NextW(snapshot, ctypes.byref(entry))
            error = ctypes.get_last_error()
            if error != ERROR_NO_MORE_FILES:
                raise ctypes.WinError(error)
        finally:
            self.close(snapshot)

    def _processes(self):
        for pid, _parent_pid, process_name in self._process_records():
            yield pid, process_name

    def is_elevated(self) -> bool:
        try:
            return bool(self.shell32.IsUserAnAdmin())
        except OSError:
            return False

    def _excluded_pids(self, extra_pids=(), *, parents=None) -> set[int]:
        excluded = {0, 4, os.getpid()}
        for pid in extra_pids or ():
            try:
                value = int(pid)
            except (TypeError, ValueError):
                continue
            if value > 0:
                excluded.add(value)
        if parents is None:
            try:
                parents = {pid: ppid for pid, ppid, _ in self._process_records()}
            except OSError:
                return excluded
        frontier = list(excluded)
        while frontier:
            current = frontier.pop()
            parent = parents.get(current)
            if parent and parent not in excluded:
                excluded.add(parent)
                frontier.append(parent)
        return excluded

    def _installer_excluded_pids(self, exclude_pids=(), *, parents=None, installer_pid=None,
                                 parent_pid=None, parent_handle=None, parent_start=None, install_directory=None):
        if parents is None:
            parents = {pid: ppid for pid, ppid, _ in self._process_records()}
        protected = {0, 4, os.getpid(), *exclude_pids}
        runtime = {installer_pid} if installer_pid and installer_pid > 4 else set()
        protected.update(runtime)
        excluded = self._excluded_pids(protected, parents=parents)
        # A candidate stays protected until this helper can verify it.
        if parent_pid and (parent_start is not None or (runtime and parents.get(installer_pid) == parent_pid)):
            excluded.add(parent_pid)
        if (runtime and parent_pid and parent_pid > 4 and parent_pid not in protected
                and parents.get(installer_pid) == parent_pid and parent_handle):
            installer_handle = None
            try:
                image = self._image_path(parent_handle)
                started = self._created(parent_handle)
                installer_handle = self.open_parent(installer_pid)
                if (installer_handle and self.kernel32.GetProcessId(parent_handle) == parent_pid
                        and 0 < started <= self._created(installer_handle)
                        and (parent_start is None or started == parent_start)
                        and (ntpath.basename(image).casefold() == "umeko.exe"
                             or _within_directory(image, install_directory))):
                    excluded.discard(parent_pid)
            except OSError:
                pass
            finally:
                self.close(installer_handle)
        while True:
            more = {pid for pid, ppid in parents.items() if ppid in runtime} - runtime
            if not more:
                return excluded | runtime
            runtime.update(more)

    def _image_path(self, handle) -> str:
        buffer = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(buffer))
        if not self.kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            raise ctypes.WinError(ctypes.get_last_error())
        return buffer.value

    def _read_memory(self, handle, address: int, size: int) -> bytes:
        buffer = ctypes.create_string_buffer(size)
        copied = ctypes.c_size_t()
        if not self.kernel32.ReadProcessMemory(handle, address, buffer, size, ctypes.byref(copied)) or copied.value != size:
            raise ctypes.WinError(ctypes.get_last_error())
        return buffer.raw

    def _query_peb(self, handle, wow64: bool = False) -> int:
        result = ctypes.c_size_t() if wow64 else _ProcessBasicInformation()
        status = self.ntdll.NtQueryInformationProcess(handle, 26 if wow64 else 0, ctypes.byref(result), ctypes.sizeof(result), None)
        if status < 0:
            raise OSError(f"NtQueryInformationProcess failed: {status:#x}")
        return result.value if wow64 else result.PebBaseAddress

    def _current_directory(self, handle) -> str:
        if self.pointer_size == 4:
            # A 32-bit helper cannot read a native 64-bit PEB with pointer-sized
            # APIs. Preserve its image result and skip this inaccessible cwd.
            host_wow64, target_wow64 = wintypes.BOOL(), wintypes.BOOL()
            if not self.kernel32.IsWow64Process(self.kernel32.GetCurrentProcess(), ctypes.byref(host_wow64)):
                raise ctypes.WinError(ctypes.get_last_error())
            if host_wow64.value:
                if not self.kernel32.IsWow64Process(handle, ctypes.byref(target_wow64)):
                    raise ctypes.WinError(ctypes.get_last_error())
                if not target_wow64.value:
                    raise OSError("A 32-bit helper cannot read a native 64-bit process current directory")
        # A 64-bit host queries ProcessWow64Information to distinguish PEB32.
        wow64_peb = self._query_peb(handle, wow64=True) if self.pointer_size == 8 else 0
        pointer_size = 4 if wow64_peb else self.pointer_size
        peb = wow64_peb or self._query_peb(handle)
        if not peb:
            return ""
        return _read_current_directory(lambda address, size: self._read_memory(handle, address, size), peb, pointer_size)

    def _direct_script(self, handle):
        # ProcessCommandLineInformation returns a local UNICODE_STRING.
        size = wintypes.ULONG()
        query = self.ntdll.NtQueryInformationProcess
        query(handle, 60, None, 0, ctypes.byref(size))
        if not 0 < size.value <= 131072:
            return ""
        data = ctypes.create_string_buffer(size.value)
        if query(handle, 60, data, len(data), ctypes.byref(size)) < 0:
            return ""
        offset = 2 * self.pointer_size
        length = ctypes.c_ushort.from_buffer(data).value
        if not length or length % 2 or offset + length > len(data):
            return ""
        command = ctypes.wstring_at(ctypes.addressof(data) + offset, length // 2)
        parse = self.shell32.CommandLineToArgvW
        parse.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_int)]
        parse.restype = ctypes.POINTER(wintypes.LPWSTR)
        count = ctypes.c_int()
        argv = parse(command, ctypes.byref(count))
        if not argv:
            return ""
        try:
            script = argv[1] if count.value > 1 else ""
            return _normalized_path(script) if ntpath.isabs(script) and ntpath.splitdrive(script)[0] else ""
        finally:
            self.kernel32.LocalFree(ctypes.cast(argv, ctypes.c_void_p))

    def _created(self, handle):
        times = [wintypes.FILETIME() for _ in range(4)]
        if not self.kernel32.GetProcessTimes(handle, *map(ctypes.byref, times)):
            raise ctypes.WinError(ctypes.get_last_error())
        return (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime

    def stop_umeko_processes(self, install_directory, *, parent_pid=None, parent_handle=None,
                             profile_dir=None, installer_pid=None, exclude_pids=(), exclude_dirs=(),
                             match_names=True, managed_processes=()):
        """Automatic pass. Never use cwd, request elevation or terminate by an unverified PID."""
        if not _safe_root(install_directory):
            raise ValueError("Invalid application directory")
        roots = [install_directory]
        if _safe_root(profile_dir) and os.path.isdir(profile_dir):
            roots.extend(ntpath.join(profile_dir, sub) for sub in
                         ("local-capabilities", "desktop-plugins", "provider-plugins"))
        roots = [_normalized_path(root) for root in roots if _safe_root(root)]
        exclude_dirs = [_normalized_path(d) for d in exclude_dirs if d]
        snapshot = wintypes.FILETIME()
        self.kernel32.GetSystemTimeAsFileTime(ctypes.byref(snapshot))
        snapshot_time = (snapshot.dwHighDateTime << 32) | snapshot.dwLowDateTime
        parents = {pid: ppid for pid, ppid, _ in self._process_records()}
        excluded = self._installer_excluded_pids(
            exclude_pids, parents=parents, installer_pid=installer_pid,
            parent_pid=parent_pid, parent_handle=parent_handle, install_directory=install_directory)
        live = parent_handle and self.wait(parent_handle, 0) == "timeout"
        created, targets = {}, set()
        owners, bundled_hosts = set(), set()
        registered = {row["pid"]: row for row in managed_processes
                      if isinstance(row, dict) and type(row.get("pid")) is int}
        excluded.update(pid for pid in parents if pid <= 4)
        # A gracefully exited launcher can leave external children behind.
        # Its pinned handle still gives us its creation time.
        if parent_handle and parent_pid and parent_pid > 4 and parent_pid not in excluded:
            try:
                image = self._image_path(parent_handle)
                if (self.kernel32.GetProcessId(parent_handle) == parent_pid
                        and ntpath.basename(image).casefold() not in _EXTERNAL_APPS
                        and not any(_within_directory(image, d) for d in exclude_dirs)):
                    created[parent_pid] = self._created(parent_handle)
                    targets.add(parent_pid)
                    owners.add(parent_pid)
            except OSError:
                pass
        with ExitStack() as stack:
            for pid in parents:
                if pid in excluded or pid == parent_pid:
                    continue
                handle = self.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
                if not handle:
                    continue
                try:
                    image = _normalized_path(self._image_path(handle))
                    started = self._created(handle)
                    if started > snapshot_time:
                        continue  # PID was recycled since the topology snapshot.
                    created[pid] = started
                    name = ntpath.basename(image).casefold()
                    host = _SCRIPT_HOSTS.fullmatch(name)
                    script = self._direct_script(handle) if host else ""
                except OSError:
                    continue
                finally:
                    self.close(handle)

                def matches(directory):
                    return _under_root(image, directory) or _under_root(script, directory)

                if name in _EXTERNAL_APPS or any(map(matches, exclude_dirs)):
                    excluded.add(pid)
                    continue
                record = registered.get(pid)
                managed = (record and record.get("start") == str(started)
                           and isinstance(record.get("image"), str)
                           and _normalized_path(record["image"]) == image)
                if host and any(_under_root(image, root) for root in roots):
                    bundled_hosts.add(pid)
                bundled = any(_under_root(script if host else image, root) for root in roots)
                dedicated = match_names and name in _OWNED_IMAGES
                if managed or bundled or dedicated:
                    targets.add(pid)
                    if name in _OWNED_IMAGES:
                        owners.add(pid)
            # Only verified Umeko launchers can claim bundled interpreter chains.
            targets.update(_descendants(owners, parents, created, excluded, bundled_hosts))
            external = {pid for pid, ppid in parents.items() if ppid in targets
                        and pid not in targets and pid in created and created[pid] >= created[ppid]}
            excluded.update(_descendants(external | (excluded & created.keys()), parents, created, set(), created))
            handles = []
            for pid in targets - excluded:
                if pid == parent_pid:
                    if not live:
                        continue
                    handle = parent_handle
                else:
                    handle = self.kernel32.OpenProcess(
                        PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE | PROCESS_TERMINATE, False, pid)
                    if not handle:
                        continue
                    stack.callback(self.close, handle)
                try:
                    if self._created(handle) == created[pid] and self.kernel32.TerminateProcess(handle, 1):
                        handles.append(handle)
                except OSError:
                    continue
            deadline = time.monotonic() + 1.5
            for handle in handles:
                self.wait(handle, max(0, int((deadline - time.monotonic()) * 1000)))
        return excluded

    def blocker_processes(self, install_directory: str, exclude_pids=()) -> list[tuple[int, str]]:
        excluded = {0, 4} | {int(pid) for pid in exclude_pids if int(pid) > 0}
        found = []
        for pid, process_name in self._processes():
            if pid in excluded:
                continue
            handle = self.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_VM_READ, False, pid)
            if not handle:
                # Image queries often remain permitted when VM_READ is denied.
                handle = self.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not handle:
                continue
            try:
                occupied = False
                try:
                    image = self._image_path(handle)
                    occupied = _within_directory(image, install_directory)
                    process_name = ntpath.basename(image) or process_name
                except OSError:
                    pass
                if not occupied:
                    try:
                        occupied = _within_directory(self._current_directory(handle), install_directory)
                    except (OSError, UnicodeError, ValueError, struct.error):
                        pass
                if occupied:
                    name = ntpath.basename(process_name)
                    if name:
                        found.append((int(pid), name))
            finally:
                self.close(handle)
        return found

    def blockers(self, install_directory: str, exclude_pids=()) -> list[str]:
        names = {}
        for _pid, name in self.blocker_processes(install_directory, exclude_pids=exclude_pids):
            names.setdefault(name.casefold(), name)
        return sorted(names.values(), key=str.casefold)

    def terminate_blockers(self, install_directory: str, exclude_pids=(), wait_ms: int = 5000) -> dict:
        excluded = {0, 4} | {int(pid) for pid in exclude_pids if int(pid) > 0}
        stopped, denied, failed = {}, {}, {}
        access_denied = False
        for pid, name in self.blocker_processes(install_directory, exclude_pids=excluded):
            handle = self.kernel32.OpenProcess(PROCESS_TERMINATE | SYNCHRONIZE, False, pid)
            if not handle:
                error = ctypes.get_last_error()
                if error == ERROR_INVALID_PARAMETER:
                    stopped.setdefault(name.casefold(), name)
                elif error == ERROR_ACCESS_DENIED:
                    access_denied = True
                    denied.setdefault(name.casefold(), name)
                else:
                    failed.setdefault(name.casefold(), name)
                continue
            try:
                terminated = bool(self.kernel32.TerminateProcess(handle, 1))
                if not terminated:
                    error = ctypes.get_last_error()
                    if self.kernel32.WaitForSingleObject(handle, 0) == WAIT_OBJECT_0:
                        stopped.setdefault(name.casefold(), name)
                    elif error == ERROR_ACCESS_DENIED:
                        access_denied = True
                        denied.setdefault(name.casefold(), name)
                    else:
                        failed.setdefault(name.casefold(), name)
                    continue
                if self.kernel32.WaitForSingleObject(handle, wait_ms) == WAIT_OBJECT_0:
                    stopped.setdefault(name.casefold(), name)
                else:
                    failed.setdefault(name.casefold(), name)
            finally:
                self.close(handle)
        remaining = self.blockers(install_directory, exclude_pids=excluded)
        return {
            "stopped": sorted(stopped.values(), key=str.casefold),
            "denied": sorted(denied.values(), key=str.casefold),
            "failed": sorted(failed.values(), key=str.casefold),
            "remaining": remaining,
            "accessDenied": access_denied,
        }

    def _elevated_stop_command(self, install_directory: str, result_file: str, excluded: set[int], launcher=()) -> tuple[str, str]:
        exclude_csv = ",".join(str(pid) for pid in sorted(excluded) if pid > 4)
        if getattr(sys, "frozen", False):
            args = ["--update-process-helper", "--stop-blockers", install_directory, result_file, exclude_csv]
        else:
            args = [os.path.abspath(__file__), "--stop-blockers", install_directory, result_file, exclude_csv]
        args.extend(map(str, launcher))
        return sys.executable, subprocess.list2cmdline(args)

    def _run_elevated_stop_blockers(self, install_directory: str, excluded: set[int], timeout_ms: int = 60000, *, launcher=()) -> dict:
        result_file = os.path.join(tempfile.gettempdir(), f"umeko-stop-blockers-{uuid.uuid4().hex}.json")
        executable, parameters = self._elevated_stop_command(install_directory, result_file, excluded, launcher)
        info = _ShellExecuteInfoW()
        info.cbSize = ctypes.sizeof(_ShellExecuteInfoW)
        info.fMask = SEE_MASK_NOCLOSEPROCESS
        info.lpVerb = "runas"
        info.lpFile = executable
        info.lpParameters = parameters
        info.lpDirectory = os.path.dirname(executable) or None
        info.nShow = SW_HIDE
        try:
            if not self.shell32.ShellExecuteExW(ctypes.byref(info)):
                error = ctypes.get_last_error()
                if error == ERROR_CANCELLED:
                    return {"cancelled": True, "elevated": False}
                raise ctypes.WinError(error)
            try:
                if info.hProcess:
                    wait_result = self.kernel32.WaitForSingleObject(info.hProcess, timeout_ms)
                    if wait_result == WAIT_TIMEOUT:
                        raise TimeoutError("Elevated process helper timed out")
            finally:
                self.close(info.hProcess)
            if not os.path.isfile(result_file):
                raise OSError("Elevated process helper did not return a result")
            with open(result_file, "r", encoding="utf-8") as stream:
                payload = json.load(stream)
            payload["elevated"] = True
            payload["cancelled"] = False
            return payload
        finally:
            try:
                os.remove(result_file)
            except OSError:
                pass

    def stop_blockers(self, install_directory: str, *, elevate: bool = True, exclude_pids=(),
                      installer_pid=None, parent_pid=None, parent_handle=None, parent_start=None) -> dict:
        parents = {pid: ppid for pid, ppid, _ in self._process_records()} if installer_pid else None
        candidate = (installer_pid and parent_pid and parent_handle and parent_pid > 4
                     and parents.get(installer_pid) == parent_pid
                     and parent_pid != os.getpid() and self.wait(parent_handle, 0) == "timeout")
        permanent = set(exclude_pids)
        if candidate:
            permanent.discard(parent_pid)
        excluded = self._installer_excluded_pids(
            permanent, parents=parents, installer_pid=installer_pid, parent_pid=parent_pid,
            parent_handle=parent_handle, parent_start=parent_start, install_directory=install_directory)
        if parent_pid and installer_pid and not candidate:
            excluded.add(parent_pid)
        # An elevated launcher may live outside the directory and have no
        # cwd lock. Use its verified handle rather than reopening by PID.
        stopped_launcher = failed_launcher = None
        if not elevate and candidate and parent_pid not in excluded and parent_start is not None:
            excluded.add(parent_pid)
            name = ntpath.basename(self._image_path(parent_handle))
            if self.kernel32.TerminateProcess(parent_handle, 1) and self.wait(parent_handle, 5000) == "exited":
                stopped_launcher = name
            else:
                failed_launcher = name
        first = self.terminate_blockers(install_directory, exclude_pids=excluded)
        if stopped_launcher and stopped_launcher not in first["stopped"]:
            first["stopped"].append(stopped_launcher)
        if failed_launcher:
            first["failed"].append(failed_launcher)
            first["remaining"].append(failed_launcher)
        needs_elevation = (
            elevate
            and not self.is_elevated()
            and (
                (candidate and parent_pid in excluded)
                or first["accessDenied"]
                or bool(first["remaining"])
                or (not first["stopped"] and not first["remaining"])
            )
        )
        if not needs_elevation:
            return {**first, "elevated": self.is_elevated(), "cancelled": False}
        launcher = ()
        if candidate:
            try:
                start = self._created(parent_handle)
            except OSError:
                start = 0  # SYNCHRONIZE only. Verify against the installer creation time after UAC.
            launcher = (installer_pid, parent_pid, start)
            excluded.discard(parent_pid)
        elevated = self._run_elevated_stop_blockers(install_directory, excluded, launcher=launcher)
        if elevated.get("cancelled"):
            return {**first, "elevated": False, "cancelled": True}
        merged_stopped = {name.casefold(): name for name in first["stopped"]}
        for name in elevated.get("stopped", []):
            merged_stopped.setdefault(name.casefold(), name)
        return {
            "stopped": sorted(merged_stopped.values(), key=str.casefold),
            "denied": elevated.get("denied", []),
            "failed": elevated.get("failed", []),
            "remaining": elevated.get("remaining", []),
            "accessDenied": bool(elevated.get("accessDenied")),
            "elevated": True,
            "cancelled": False,
            **({"error": elevated["error"]} if elevated.get("error") else {}),
        }


def _open_inherited_stream(standard_handle: int, mode: str):
    """Own a duplicate of a pipe inherited by a windowed Python executable.

    PyInstaller windowed programs have no Python stdio objects, even when their
    launcher supplies pipe handles. Never attach a console or take ownership of
    the original handle: the CRT descriptor and returned stream own only a copy.
    """
    import msvcrt

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetStdHandle.argtypes = [wintypes.DWORD]
    kernel32.GetStdHandle.restype = wintypes.HANDLE
    kernel32.GetCurrentProcess.argtypes = []
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.DuplicateHandle.argtypes = [wintypes.HANDLE, wintypes.HANDLE, wintypes.HANDLE, ctypes.POINTER(wintypes.HANDLE), wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.DuplicateHandle.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    original = kernel32.GetStdHandle(standard_handle)
    if not original or original == ctypes.c_void_p(-1).value:
        raise OSError("Inherited updater protocol pipe is unavailable")
    process = kernel32.GetCurrentProcess()
    duplicate = wintypes.HANDLE()
    if not kernel32.DuplicateHandle(process, original, process, ctypes.byref(duplicate), 0, False, 2):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        descriptor = msvcrt.open_osfhandle(duplicate.value, os.O_BINARY | (os.O_RDONLY if mode == "r" else os.O_WRONLY))
    except BaseException:
        kernel32.CloseHandle(duplicate)
        raise
    try:
        return os.fdopen(descriptor, mode, encoding="utf-8", newline="\n")
    except BaseException:
        os.close(descriptor)
        raise


def _emit(value, output):
    print(json.dumps(value, ensure_ascii=True), file=output, flush=True)


def main(argv=None) -> int:
    api = None
    parent_handle = None
    streams = ExitStack()
    arguments = sys.argv[1:] if argv is None else argv
    if arguments and arguments[0] == "--stop-blockers":
        result_file = arguments[2] if len(arguments) >= 3 else ""
        try:
            if len(arguments) not in (3, 4, 7):
                raise ValueError("Expected installation directory and result file")
            install_directory = arguments[1]
            exclude_raw = arguments[3] if len(arguments) >= 4 else ""
            if not ntpath.isabs(install_directory) or not ntpath.isabs(result_file):
                raise ValueError("Paths must be absolute")
            exclude_pids = [int(item) for item in exclude_raw.split(",") if item.strip().isdigit()]
            api = WindowsAPI()
            launcher = {}
            if len(arguments) == 7:
                installer, parent, start = map(int, arguments[4:])
                parent_handle = api.open_parent(parent)
                if not start and parent_handle:
                    try:
                        start = api._created(parent_handle)
                    except OSError:
                        pass  # Zero cannot validate against a real creation time.
                launcher = dict(installer_pid=installer, parent_pid=parent,
                                parent_handle=parent_handle, parent_start=start)
            try:
                outcome = api.stop_blockers(install_directory, elevate=False, exclude_pids=exclude_pids, **launcher)
            finally:
                if parent_handle:
                    api.close(parent_handle)
            with open(result_file, "w", encoding="utf-8") as stream:
                json.dump(outcome, stream, ensure_ascii=True)
            return 0
        except Exception as error:
            if result_file and ntpath.isabs(result_file):
                try:
                    with open(result_file, "w", encoding="utf-8") as stream:
                        json.dump({"error": str(error)}, stream, ensure_ascii=True)
                except OSError:
                    pass
            return 1
    output = sys.stdout
    try:
        if output is None:
            output = streams.enter_context(_open_inherited_stream(-11, "w"))
        elif hasattr(output, "reconfigure"):
            # Node speaks UTF-8 even when Windows redirected stdio uses CP936.
            output.reconfigure(encoding="utf-8", newline="\n")
        if len(arguments) != 2:
            raise ValueError("Expected parent PID and installation directory")
        pid = int(arguments[0])
        if pid <= 0 or pid > 0xFFFFFFFF:
            raise ValueError("Invalid parent PID")
        install_directory = arguments[1]
        if not ntpath.isabs(install_directory):
            raise ValueError("Installation directory must be absolute")
        api = WindowsAPI()
        parent_handle = api.open_parent(pid)
        input_stream = sys.stdin
        if input_stream is None:
            input_stream = streams.enter_context(_open_inherited_stream(-10, "r"))
        elif hasattr(input_stream, "reconfigure"):
            input_stream.reconfigure(encoding="utf-8", newline="\n")
        _emit({"state": "ready"}, output)
        protected = set()
        launcher = {}
        for line in input_stream:
            command = json.loads(line)
            if command.get("command") == "wait":
                timeout = command.get("timeout", 120000)
                if isinstance(timeout, bool) or not isinstance(timeout, int) or not 0 <= timeout < 0xFFFFFFFF:
                    raise ValueError("Invalid wait timeout")
                _emit({"state": api.wait(parent_handle, timeout)}, output)
            elif command.get("command") == "stop-umeko":
                launcher = dict(installer_pid=command.get("installerPid"), parent_pid=pid, parent_handle=parent_handle)
                # Manual lock handling excludes the installer, not external apps
                # protected only during automatic cleanup.
                protected = api._installer_excluded_pids(
                    command.get("excludePids", ()), install_directory=install_directory, **launcher)
                api.stop_umeko_processes(
                    install_directory, **launcher, profile_dir=command.get("profileDir"),
                    exclude_pids=command.get("excludePids", ()), exclude_dirs=command.get("excludeDirs", ()),
                    match_names=command.get("matchNames", True),
                    managed_processes=command.get("managedProcesses", ()))
                _emit({"state": "cleaned", "exited": api.wait(parent_handle, 0) == "exited"}, output)
            elif command.get("command") == "blockers":
                exclusions = {"exclude_pids": protected} if protected else {}
                _emit({"state": "blockers", "names": api.blockers(install_directory, **exclusions)}, output)
            elif command.get("command") == "stop_blockers":
                elevate = bool(command.get("elevate", True))
                exclusions = {"exclude_pids": protected} if protected else {}
                outcome = api.stop_blockers(install_directory, elevate=elevate, **exclusions, **launcher)
                _emit({"state": "stopped", **outcome}, output)
            else:
                raise ValueError("Unknown Windows helper command")
        return 0
    except Exception as error:
        if output is not None:
            _emit({"state": "error", "message": str(error)}, output)
        return 1
    finally:
        if api is not None:
            api.close(parent_handle)
        streams.close()


if __name__ == "__main__":
    raise SystemExit(main())
