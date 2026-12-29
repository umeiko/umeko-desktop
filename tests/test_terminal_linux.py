"""Linux job control, descriptor isolation and shutdown under PTY backpressure."""
import errno
import importlib.util
import json
import os
from pathlib import Path
import shlex
import signal
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch


@unittest.skipUnless(sys.platform.startswith('linux'), 'Linux PTY backend')
class LinuxTerminalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        plugin = Path(__file__).resolve().parents[1] / 'umeko-plugins/terminal'
        spec = importlib.util.spec_from_file_location('linux_pty', plugin/'scripts/pty_backend.py')
        cls.backend = importlib.util.module_from_spec(spec)
        sys.path.insert(0, str(plugin/'vendor'))
        try:
            spec.loader.exec_module(cls.backend)
        finally:
            sys.path.pop(0)

    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix='pty workspace ')
        self.addCleanup(directory.cleanup)
        self.cwd = Path(directory.name)
        self.env = dict(os.environ, PTY_TEST='environment value')

    def start(self, *argv):
        terminal = self.backend.NativePty(list(argv), self.cwd, self.env, 80, 24)
        self.addCleanup(terminal.close)
        return terminal

    def wait_for(self, predicate, message, timeout=5):
        deadline = time.monotonic() + timeout
        while not predicate():
            if time.monotonic() >= deadline:
                self.fail(message)
            time.sleep(.01)

    def test_frozen_worker_uses_desktop_entry_before_qt(self):
        # Emulate the PyInstaller executable, which does not accept python -c.
        entry = Path(__file__).resolve().parents[1] / 'main.py'
        launcher = self.cwd / 'Umeko'
        launcher.write_text('#!/bin/sh\nexec ' + shlex.join([sys.executable, '-I', '-S', str(entry)]) + ' "$@"\n')
        launcher.chmod(0o700)
        with patch.object(sys, 'frozen', True, create=True), patch.object(sys, 'executable', str(launcher)):
            with self.assertRaises(FileNotFoundError):
                self.start('./missing')
            terminal = self.start('/bin/sh', '-c', 'printf "%s" "$1" > result', 'sh', 'two words')
        self.wait_for(lambda: not terminal.isalive(), 'PTY launcher did not exec the command')
        self.assertEqual(terminal.exit_code(), 0)
        self.assertEqual((self.cwd / 'result').read_text(), 'two words')

    def test_synchronous_launch_errors(self):
        command = self.cwd/'program'
        for contents, mode, error, code in (
            (None, 0, FileNotFoundError, errno.ENOENT),
            ('', 0o600, PermissionError, errno.EACCES),
            ('#!/nonexistent/interp\n', 0o700, FileNotFoundError, errno.ENOENT),
            ('invalid executable', 0o700, OSError, errno.ENOEXEC),
        ):
            with self.subTest(contents=contents):
                if contents is not None:
                    command.write_text(contents)
                    command.chmod(mode)
                before = set(os.listdir('/proc/self/fd'))
                children = Path('/proc/thread-self/children')
                previous = children.read_text()
                with self.assertRaises(error) as caught:
                    self.start('./program')
                self.assertEqual(caught.exception.errno, code)
                self.assertEqual(children.read_text(), previous)
                self.assertEqual(set(os.listdir('/proc/self/fd')), before)

    def test_inheritable_parent_fd_is_closed_only_in_child(self):
        import fcntl
        with (self.cwd/'parent').open('w') as stream:
            fd = fcntl.fcntl(stream, fcntl.F_DUPFD, 80)
            self.addCleanup(os.close, fd)
            os.set_inheritable(fd, True)
            terminal = self.start(sys.executable, '-c',
                                  'import os; os._exit(int(any(int(n)>2 and os.path.exists('
                                  '"/proc/self/fd/"+n) for n in os.listdir("/proc/self/fd"))))')
            self.wait_for(lambda: not terminal.isalive(), 'fd probe did not exit')
            self.assertEqual(terminal.exit_code(), 0)
            self.assertTrue(os.get_inheritable(fd))

    def test_paused_reader_resumes_and_accepts_interrupt(self):
        probe = """
import os, signal, time, tty
from pathlib import Path
tty.setcbreak(0)
signal.signal(signal.SIGINT, lambda *_: Path('interrupt').touch())
Path('ready').touch()
time.sleep(5.6)
with open('received', 'wb', buffering=0) as out:
    while out.tell() < 75005:
        out.write(os.read(0, 4096))
while not Path('interrupt').exists():
    time.sleep(.01)
"""
        terminal = self.start(sys.executable, '-c', probe)
        self.wait_for((self.cwd/'ready').exists, 'reader not ready')
        chunks = [c*15000 for c in 'abcde']
        for chunk in chunks:
            terminal.write(chunk)
        received = self.cwd/'received'
        self.wait_for(lambda: received.exists() and received.stat().st_size == 75000,
                      'reader did not drain 75 KB', timeout=9)
        self.assertEqual(received.read_bytes(), ''.join(chunks).encode())
        self.assertTrue(terminal.input.empty())
        self.assertTrue(terminal.writer.is_alive())
        terminal.write('hello')
        self.wait_for(lambda: received.read_bytes().endswith(b'hello'), 'lost follow-up input')
        terminal.write('\x03')
        self.wait_for((self.cwd/'interrupt').exists, 'lost Ctrl+C')

    def test_wake_descriptors_closed_on_drop_and_child_exit(self):
        before = set(os.listdir('/proc/self/fd'))
        terminal = self.backend.NativePty(['/bin/sleep', '30'], self.cwd, self.env, 80, 24)
        self.assertFalse(os.get_inheritable(terminal._wake_r))
        self.assertFalse(os.get_inheritable(terminal._wake_w))
        writer = terminal.writer
        del terminal
        self.assertFalse(writer.is_alive())
        self.assertEqual(set(os.listdir('/proc/self/fd')), before)

        terminal = self.start('/bin/sh', '-c', 'stty -icanon -echo && touch ready && exec sleep 30')
        self.wait_for((self.cwd/'ready').exists, 'tty not ready')
        for _ in range(5):
            terminal.write('x'*15000)
        self.wait_for(lambda: 0 < terminal.input.qsize() < 5, 'writer never started')
        os.kill(terminal.pid, signal.SIGKILL)
        terminal.writer.join(1)
        self.assertFalse(terminal.writer.is_alive())
        terminal.close()
        self.assertEqual(set(os.listdir('/proc/self/fd')), before)

    def test_session_tty_signals_cwd_and_environment(self):
        probe = """
import json, os, signal, time
from pathlib import Path
signal.signal(signal.SIGWINCH, lambda *_: Path('resize').write_text(str(tuple(os.get_terminal_size()))))
signal.signal(signal.SIGINT, lambda *_: Path('interrupt').touch())
Path('report').write_text(json.dumps([
    os.getpid(), os.getsid(0), os.getpgrp(), os.tcgetpgrp(0),
    os.ttyname(0), [os.isatty(i) for i in range(3)], os.getcwd(), os.environ['PTY_TEST'],
    sorted(signal.pthread_sigmask(signal.SIG_BLOCK, [])), list(os.get_terminal_size())]))
Path('ready').touch()
while not Path('interrupt').exists():
    time.sleep(.01)
"""
        mask = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGUSR1})
        try:
            terminal = self.start(sys.executable, '-c', probe)
        finally:
            signal.pthread_sigmask(signal.SIG_SETMASK, mask)
        self.wait_for((self.cwd/'ready').exists, 'signal probe did not start')
        info = json.loads((self.cwd/'report').read_text())
        self.assertEqual(info[:4], [terminal.pid]*4)
        self.assertRegex(info[4], r'^/dev/pts/\d+$')
        self.assertEqual(info[5:], [[True]*3, str(self.cwd), self.env['PTY_TEST'],
                                    sorted(mask | {signal.SIGUSR1}), [80, 24]])
        terminal.resize(111, 33)
        resize = self.cwd/'resize'
        self.wait_for(lambda: resize.exists() and resize.read_text() == '(111, 33)', 'no SIGWINCH')
        terminal.write('\x03')
        self.wait_for(lambda: not terminal.isalive(), 'no SIGINT')
        self.assertTrue((self.cwd/'interrupt').exists())
        self.assertEqual(terminal.exit_code(), 0)

    def test_close_cancels_blocked_input_and_kills_background_job(self):
        terminal = self.start('/bin/bash', '--noprofile', '--norc', '-i')
        terminal.write("stty -echo -icanon; (trap '' HUP TERM; exec sleep 300) & "
                       "echo $! >child; kill -STOP $$\n")
        shell = Path(f'/proc/{terminal.pid}/stat')
        self.wait_for(lambda: shell.read_text().split()[2] == 'T', 'shell did not stop')
        child = int((self.cwd/'child').read_text())
        self.assertEqual(os.getsid(child), terminal.pid)
        self.assertNotEqual(os.getpgid(child), terminal.pid)
        status = Path(f'/proc/{child}/stat')
        self.wait_for(lambda: '(sleep)' in status.read_text(), 'background sleep did not start')
        for _ in range(5):
            terminal.write('x'*15000)
        time.sleep(.1)
        self.assertGreater(terminal.input.qsize(), 0)
        errors = []

        def close():
            try:
                terminal.close()
            except Exception as error:
                errors.append(error)

        closer = threading.Thread(target=close, daemon=True)
        started = time.monotonic()
        closer.start()
        self.wait_for(lambda: terminal.closed, 'close never started')
        observer = threading.Thread(target=terminal.exit_code, daemon=True)
        observer.start()
        observer.join(.2)
        self.assertFalse(observer.is_alive(), 'exit_code waited for close')
        closer.join(1)
        self.assertLess(time.monotonic() - started, 1)
        self.assertFalse(closer.is_alive(), 'close hung on blocked input')
        self.assertFalse(errors)
        self.assertFalse(terminal.writer.is_alive())
        self.assertFalse(shell.exists())
        # A container init may not have reaped an orphaned zombie yet.
        try:
            self.assertEqual(status.read_text().split()[2], 'Z')
        except FileNotFoundError:
            pass
