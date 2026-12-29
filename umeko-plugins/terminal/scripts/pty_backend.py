"""Native ConPTY on Windows; a controlling POSIX PTY on macOS/Linux."""
import os, queue, signal, subprocess, sys, threading, time


class Writer:
    def start_writer(self):
        self.input=queue.Queue(maxsize=64);self.closed=False
        self.writer=threading.Thread(target=self.write_loop,daemon=True);self.writer.start()
    def write(self,text):
        if self.closed:raise OSError('Terminal is closed')
        try:self.input.put_nowait(text.encode('utf-8'))
        except queue.Full:raise OSError('Terminal input queue is full') from None
    def write_loop(self):
        while True:
            data=self.input.get()
            if data is None:return
            try:self.write_bytes(data)
            except OSError:return
    def stop_writer(self):
        try:self.input.put_nowait(None)
        except queue.Full:pass


if os.name=='nt':
    import ctypes as C
    from ctypes import wintypes as W
    class COORD(C.Structure):_fields_=[('X',C.c_short),('Y',C.c_short)]
    class STARTUPINFO(C.Structure):
        _fields_=[('cb',W.DWORD),('lpReserved',W.LPWSTR),('lpDesktop',W.LPWSTR),('lpTitle',W.LPWSTR),('dwX',W.DWORD),('dwY',W.DWORD),('dwXSize',W.DWORD),('dwYSize',W.DWORD),('dwXCountChars',W.DWORD),('dwYCountChars',W.DWORD),('dwFillAttribute',W.DWORD),('dwFlags',W.DWORD),('wShowWindow',W.WORD),('cbReserved2',W.WORD),('lpReserved2',C.c_void_p),('hStdInput',W.HANDLE),('hStdOutput',W.HANDLE),('hStdError',W.HANDLE)]
    class STARTUPINFOEX(C.Structure):_fields_=[('StartupInfo',STARTUPINFO),('lpAttributeList',C.c_void_p)]
    class PROCESS_INFORMATION(C.Structure):_fields_=[('hProcess',W.HANDLE),('hThread',W.HANDLE),('dwProcessId',W.DWORD),('dwThreadId',W.DWORD)]
    class BASIC_LIMIT(C.Structure):
        _fields_=[('PerProcessUserTimeLimit',C.c_longlong),('PerJobUserTimeLimit',C.c_longlong),('LimitFlags',W.DWORD),('MinimumWorkingSetSize',C.c_size_t),('MaximumWorkingSetSize',C.c_size_t),('ActiveProcessLimit',W.DWORD),('Affinity',C.c_size_t),('PriorityClass',W.DWORD),('SchedulingClass',W.DWORD)]
    class IO_COUNTERS(C.Structure):_fields_=[(name,C.c_ulonglong) for name in ('ReadOperationCount','WriteOperationCount','OtherOperationCount','ReadTransferCount','WriteTransferCount','OtherTransferCount')]
    class EXTENDED_LIMIT(C.Structure):_fields_=[('BasicLimitInformation',BASIC_LIMIT),('IoInfo',IO_COUNTERS),('ProcessMemoryLimit',C.c_size_t),('JobMemoryLimit',C.c_size_t),('PeakProcessMemoryUsed',C.c_size_t),('PeakJobMemoryUsed',C.c_size_t)]
    kernel=C.WinDLL('kernel32',use_last_error=True)
    def bind(name,arguments,result):
        fn=getattr(kernel,name);fn.argtypes=arguments;fn.restype=result;return fn
    CreatePipe=bind('CreatePipe',[C.POINTER(W.HANDLE),C.POINTER(W.HANDLE),C.c_void_p,W.DWORD],W.BOOL)
    CloseHandle=bind('CloseHandle',[W.HANDLE],W.BOOL)
    CreatePseudoConsole=bind('CreatePseudoConsole',[COORD,W.HANDLE,W.HANDLE,W.DWORD,C.POINTER(W.HANDLE)],C.c_long)
    ResizePseudoConsole=bind('ResizePseudoConsole',[W.HANDLE,COORD],C.c_long)
    ClosePseudoConsole=bind('ClosePseudoConsole',[W.HANDLE],None)
    Initialize=bind('InitializeProcThreadAttributeList',[C.c_void_p,W.DWORD,W.DWORD,C.POINTER(C.c_size_t)],W.BOOL)
    Update=bind('UpdateProcThreadAttribute',[C.c_void_p,W.DWORD,C.c_size_t,C.c_void_p,C.c_size_t,C.c_void_p,C.c_void_p],W.BOOL)
    Delete=bind('DeleteProcThreadAttributeList',[C.c_void_p],None)
    CreateProcess=bind('CreateProcessW',[W.LPCWSTR,W.LPWSTR,C.c_void_p,C.c_void_p,W.BOOL,W.DWORD,C.c_void_p,W.LPCWSTR,C.POINTER(STARTUPINFO),C.POINTER(PROCESS_INFORMATION)],W.BOOL)
    CreateJob=bind('CreateJobObjectW',[C.c_void_p,W.LPCWSTR],W.HANDLE)
    SetJob=bind('SetInformationJobObject',[W.HANDLE,C.c_int,C.c_void_p,W.DWORD],W.BOOL)
    AssignJob=bind('AssignProcessToJobObject',[W.HANDLE,W.HANDLE],W.BOOL)
    TerminateJob=bind('TerminateJobObject',[W.HANDLE,W.UINT],W.BOOL)
    TerminateProcess=bind('TerminateProcess',[W.HANDLE,W.UINT],W.BOOL)
    ResumeThread=bind('ResumeThread',[W.HANDLE],W.DWORD)
    Wait=bind('WaitForSingleObject',[W.HANDLE,W.DWORD],W.DWORD)
    ExitCode=bind('GetExitCodeProcess',[W.HANDLE,C.POINTER(W.DWORD)],W.BOOL)
    Read=bind('ReadFile',[W.HANDLE,C.c_void_p,W.DWORD,C.POINTER(W.DWORD),C.c_void_p],W.BOOL)
    Write=bind('WriteFile',[W.HANDLE,C.c_void_p,W.DWORD,C.POINTER(W.DWORD),C.c_void_p],W.BOOL)
    SetCtrlHandler=bind('SetConsoleCtrlHandler',[C.c_void_p,W.BOOL],W.BOOL)
    def check(value):
        if not value:raise C.WinError(C.get_last_error())

    class NativePty(Writer):
        def __init__(self,argv,cwd,env,columns,rows):
            self.read_handle=W.HANDLE();self.write_handle=W.HANDLE();self.console=W.HANDLE();self.process=None;self.job=None;self.pid=0;self._exit=None
            input_read=W.HANDLE();output_write=W.HANDLE();attributes=None;started=False
            try:
                check(CreatePipe(C.byref(input_read),C.byref(self.write_handle),None,0));check(CreatePipe(C.byref(self.read_handle),C.byref(output_write),None,0))
                result=CreatePseudoConsole(COORD(columns,rows),input_read,output_write,0,C.byref(self.console))
                if result:raise OSError('CreatePseudoConsole failed: 0x%08x'%(result&0xffffffff))
                size=C.c_size_t();Initialize(None,1,0,C.byref(size));attributes=C.create_string_buffer(size.value)
                check(Initialize(attributes,1,0,C.byref(size)));check(Update(attributes,0,0x00020016,self.console,C.sizeof(W.HANDLE),None,None))
                startup=STARTUPINFOEX();startup.StartupInfo.cb=C.sizeof(startup);startup.lpAttributeList=C.cast(attributes,C.c_void_p)
                # A JSONL worker has redirected stdio. Force the child to use
                # ConPTY instead of duplicating those parent pipe handles.
                # https://github.com/microsoft/terminal/discussions/15814
                startup.StartupInfo.dwFlags=0x00000100
                command=C.create_unicode_buffer(subprocess.list2cmdline(argv));environment=C.create_unicode_buffer('\0'.join(key+'='+value for key,value in sorted(env.items(),key=lambda pair:pair[0].upper()))+'\0\0')
                process=PROCESS_INFORMATION()
                # A launcher may have inherited CREATE_NEW_PROCESS_GROUP's
                # ignore-Ctrl+C flag. Clear it before spawning this PTY child.
                # https://github.com/microsoft/terminal/issues/5460
                SetCtrlHandler(None,False)
                check(CreateProcess(argv[0],command,None,None,False,0x00080000|0x00000400|0x00000004,environment,str(cwd),C.byref(startup.StartupInfo),C.byref(process)))
                self.process=process.hProcess;self.pid=process.dwProcessId
                try:
                    self.job=CreateJob(None,None);check(self.job);limits=EXTENDED_LIMIT();limits.BasicLimitInformation.LimitFlags=0x2000
                    check(SetJob(self.job,9,C.byref(limits),C.sizeof(limits)));check(AssignJob(self.job,self.process))
                    self.start_writer()
                    if ResumeThread(process.hThread)==0xffffffff:raise C.WinError(C.get_last_error())
                    started=True
                finally:CloseHandle(process.hThread)
            finally:
                if attributes:Delete(attributes)
                if input_read:CloseHandle(input_read)
                if output_write:CloseHandle(output_write)
                if not started:
                    if self.process:TerminateProcess(self.process,1);CloseHandle(self.process)
                    if self.console:ClosePseudoConsole(self.console)
                    if self.job:CloseHandle(self.job)
                    if self.read_handle:CloseHandle(self.read_handle)
                    if self.write_handle:CloseHandle(self.write_handle)
        def read(self):
            buffer=C.create_string_buffer(32768);count=W.DWORD()
            if not Read(self.read_handle,buffer,len(buffer),C.byref(count),None):
                if C.get_last_error() in (6,109,232):return b''
                raise C.WinError(C.get_last_error())
            return buffer.raw[:count.value]
        def write_bytes(self,data):
            while data:
                count=W.DWORD();check(Write(self.write_handle,data,len(data),C.byref(count),None));data=data[count.value:]
        def resize(self,columns,rows):
            if not self.closed:
                result=ResizePseudoConsole(self.console,COORD(columns,rows))
                if result:raise OSError('ResizePseudoConsole failed')
        def isalive(self):return not self.closed and Wait(self.process,0)==258
        def exit_code(self):
            if self.closed:return self._exit
            code=W.DWORD();return code.value if ExitCode(self.process,C.byref(code)) and code.value!=259 else None
        def close(self):
            if self.closed:return
            self._exit=self.exit_code();self.closed=True;self.stop_writer();TerminateJob(self.job,0)
            # The reader keeps draining while ClosePseudoConsole emits its final frame.
            ClosePseudoConsole(self.console);self.writer.join(.5)
            for handle in (self.job,self.process,self.write_handle,self.read_handle):
                if handle:CloseHandle(handle)
elif sys.platform.startswith('linux'):
    import fcntl
    import select
    import weakref
    import struct
    import termios
    from ptyprocess import PtyProcess

    # Keep Python callbacks out of the fork-to-exec interval in the threaded
    # worker. posix_spawn maps the error pipe to fd 3 in this fresh interpreter.
    _EXEC = """
import os, signal, sys
try:
    os.set_inheritable(3, False)
    signal.signal(signal.SIGPIPE, signal.SIG_DFL)
    os.chdir(sys.argv[1])
    os.execvp(sys.argv[2], sys.argv[2:])
except OSError as exc:
    os.write(3, str(exc.errno).encode())
    os._exit(127)
"""

    def _launch(argv, cwd, env, slave, err_w):
        # Open after setsid to acquire the controlling tty.
        actions = [(os.POSIX_SPAWN_OPEN, 0, os.ttyname(slave), os.O_RDWR, 0),
                   (os.POSIX_SPAWN_DUP2, 0, 1), (os.POSIX_SPAWN_DUP2, 0, 2),
                   (os.POSIX_SPAWN_DUP2, err_w, 3)]
        if hasattr(os, 'POSIX_SPAWN_CLOSEFROM'):
            actions.append((os.POSIX_SPAWN_CLOSEFROM, 4))
        else:
            actions.extend((os.POSIX_SPAWN_CLOSE, int(fd))
                           for fd in os.listdir('/proc/self/fd') if int(fd) > 3)
        command = [sys.executable, '-I', '-S', '-c', _EXEC, os.path.abspath(cwd), *argv]
        return os.posix_spawn(sys.executable, command, env, setsid=True, file_actions=actions)

    def spawn_pty(argv, cwd, env, columns, rows):
        master, slave = os.openpty()
        try:
            os.set_blocking(master, False)
            fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack('HHHH', rows, columns, 0, 0))
            err_r, err_w = os.pipe2(os.O_CLOEXEC)
            try:
                try:
                    pid = _launch(argv, cwd, env, slave, err_w)
                finally:
                    os.close(err_w)
                error = os.read(err_r, 32)
            finally:
                os.close(err_r)
            if error:
                os.waitpid(pid, 0)
                code = int(error)
                raise OSError(code, os.strerror(code))
            return PtyProcess(pid, master)
        except BaseException:
            os.close(master)
            raise
        finally:
            os.close(slave)

    def _session_groups(sid):
        # Job-control shells put background jobs in their own process groups.
        # Those groups can still own the slave after the leader has exited.
        groups = set()
        for name in os.listdir('/proc'):
            if not name.isdigit():
                continue
            try:
                with open('/proc/' + name + '/stat', 'rb') as status:
                    # comm can contain whitespace and closing parentheses.
                    state, _, group, session = status.read().rsplit(b') ', 1)[1].split()[:4]
                if int(session) == sid and state != b'Z' and int(group) > 0:
                    groups.add(int(group))
            except (FileNotFoundError, ProcessLookupError, PermissionError):
                continue
        return groups

    class NativePty:
        # The writer thread owns the session, so it must not keep the public
        # handle alive when its caller drops it without calling close().
        def __init__(self, *args, **kwargs):
            self._session = _Session(*args, **kwargs)
            self._cleanup = weakref.finalize(self, self._session.close)

        def close(self):
            self._cleanup()

        def __getattr__(self, name):
            return getattr(self._session, name)

    class _Session(Writer):
        def __init__(self, argv, cwd, env, columns, rows):
            self._reap = threading.Lock()
            self._io = threading.Lock()
            self._waiters = 0
            self._write_error = None
            self._wake_r, self._wake_w = os.pipe2(os.O_CLOEXEC | os.O_NONBLOCK)
            try:
                self.process = spawn_pty(argv, cwd, env, columns, rows)
                self.pid = self.process.pid
                try:
                    self.start_writer()
                except BaseException:
                    self.process.close(force=True)
                    raise
            except BaseException:
                os.close(self._wake_r)
                os.close(self._wake_w)
                raise

        def _ready(self, event):
            # Leave the wake byte unread so both reader and writer see it.
            poller = select.poll()
            with self._io:
                if self.closed:
                    return False
                fd = self.process.fd
                poller.register(fd, event)
                poller.register(self._wake_r, select.POLLIN)
                self._waiters += 1
            try:
                events = dict(poller.poll())
            finally:
                # A reader may be descheduled between register() and poll().
                # Keep the wake descriptor valid until the last waiter leaves.
                with self._io:
                    self._waiters -= 1
                    if self.closed and not self._waiters:
                        os.close(self._wake_r)
            if self.closed or self._wake_r in events:
                return False
            if event == select.POLLOUT and events.get(fd, 0) & (
                    select.POLLHUP | select.POLLERR | select.POLLNVAL):
                self._write_error = 'Terminal disconnected'
                raise OSError(self._write_error)
            return True

        def read(self):
            while self._ready(select.POLLIN):
                with self._io:
                    if self.closed:
                        break
                    try:
                        return os.read(self.process.fd, 32768)
                    except BlockingIOError:
                        continue
                    except OSError:
                        break
            return b''

        def write(self, text):
            if self._write_error:
                raise OSError(self._write_error)
            super().write(text)

        def write_bytes(self, data):
            # Bypass BufferedRWPair: a blocked buffered write would also
            # prevent fileobj.close() from acquiring the buffer's lock.
            while data:
                if not self._ready(select.POLLOUT):
                    raise OSError('Terminal is closed')
                with self._io:
                    if self.closed:
                        raise OSError('Terminal is closed')
                    try:
                        data = data[os.write(self.process.fd, data):]
                    except BlockingIOError:
                        continue
                    except OSError as exc:
                        self._write_error = str(exc)
                        raise

        def resize(self, columns, rows):
            with self._io:
                if not self.closed:
                    self.process.setwinsize(rows, columns)

        def _running(self):
            # Raw reads never set PtyProcess.flag_eof, so isalive uses WNOHANG.
            with self._reap:
                return self.process.isalive()

        def isalive(self):
            return not self.closed and self._running()

        def exit_code(self):
            with self._reap:
                return self.process.exitstatus

        def _terminate_session(self):
            for sig, grace in ((signal.SIGHUP, .15), (signal.SIGTERM, .15), (signal.SIGKILL, .5)):
                groups = _session_groups(self.pid)
                if self._running():
                    groups.add(self.pid)
                for group in groups:
                    try:
                        os.killpg(group, sig)
                    except ProcessLookupError:
                        pass
                deadline = time.monotonic() + grace
                while time.monotonic() < deadline:
                    if not self._running() and not _session_groups(self.pid):
                        return
                    time.sleep(.01)
            if self._running() or _session_groups(self.pid):
                raise TimeoutError('Terminal session did not terminate')

        def close(self):
            with self._io:
                if self.closed:
                    return
                self.closed = True
                os.write(self._wake_w, b'x')
                os.close(self._wake_w)
                if not self._waiters:
                    os.close(self._wake_r)
            self.stop_writer()
            try:
                self._terminate_session()
            finally:
                self.writer.join(.5)
                self.process.fileobj.close()
                self.process.closed = True
                self.process.fd = -1
else:
    from ptyprocess import PtyProcess

    class NativePty(Writer):
        def __init__(self,argv,cwd,env,columns,rows):
            self.process=PtyProcess.spawn(argv,cwd=str(cwd),env=env,dimensions=(rows,columns))
            self.lifecycle=threading.Lock()
            self.pid=self.process.pid;self._exit=None;self.start_writer()
        def read(self):
            # PtyProcess.read holds its BufferedRWPair's reader lock while
            # waiting for output. Its close() needs that same lock before it
            # can terminate a shell which ignores SIGHUP, so read the raw PTY
            # descriptor instead and let close reach its termination path.
            try:return os.read(self.process.fd,32768)
            except (EOFError,OSError):return b''
        def write_bytes(self,data):
            while data:data=data[self.process.write(data):]
        def resize(self,columns,rows):
            if not self.closed:self.process.setwinsize(rows,columns)
        def isalive(self):
            # PtyProcess.isalive() reaps the child. Only one caller may
            # reach waitpid, including terminate()'s internal probes.
            with self.lifecycle:
                return not self.closed and self.process.isalive()
        def exit_code(self):
            with self.lifecycle:
                return self._exit if self.closed else self.process.exitstatus
        def close(self):
            with self.lifecycle:
                self._close()
        def _close(self):
            if self.closed:return
            self.closed=True;self.stop_writer();groups={self.pid}
            try:
                foreground=os.tcgetpgrp(self.process.fd)
                if foreground>0 and os.getsid(foreground)==self.pid:groups.add(foreground)
            except OSError:pass
            for group in groups:
                try:os.killpg(group,signal.SIGHUP)
                except ProcessLookupError:pass
            # macOS close(fd) can wait for an in-flight read. Terminate the
            # shell first so that reader can finish even when SIGHUP is ignored.
            self.process.terminate(force=True)
            self.process.close(force=True);self._exit=self.process.exitstatus;self.writer.join(.5)
