"""Linux job control, descriptor isolation and shutdown under PTY backpressure."""
import importlib.util
import json
import os
from pathlib import Path
import signal
import sys
import tempfile
import threading
import time
import unittest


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

    def wait_for(self, predicate, message):
        deadline = time.monotonic() + 5
        while not predicate():
            if time.monotonic() >= deadline:
                self.fail(message)
            time.sleep(.01)

    def test_synchronous_launch_errors(self):
        command = self.cwd/'missing'
        for error in (FileNotFoundError, PermissionError):
            with self.assertRaises(error):
                self.start('./missing')
            command.touch(mode=0o600)

    def test_inheritable_parent_fd_is_closed_only_in_child(self):
        with (self.cwd/'parent').open('w') as stream:
            fd = stream.fileno()
            os.set_inheritable(fd, True)
            terminal = self.start(sys.executable, '-c',
                                  f'import os; os._exit(int(os.path.exists("/proc/self/fd/{fd}")))')
            self.wait_for(lambda: not terminal.isalive(), 'fd probe did not exit')
            self.assertEqual(terminal.exit_code(), 0)
            self.assertTrue(os.get_inheritable(fd))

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
        closer.start()
        self.wait_for(lambda: terminal.closed, 'close never started')
        observer = threading.Thread(target=terminal.exit_code, daemon=True)
        observer.start()
        observer.join(.2)
        self.assertFalse(observer.is_alive(), 'exit_code waited for close')
        closer.join(2)
        self.assertFalse(closer.is_alive(), 'close hung on blocked input')
        self.assertFalse(errors)
        self.assertFalse(terminal.writer.is_alive())
        self.assertFalse(shell.exists())
        # A container init may not have reaped an orphaned zombie yet.
        try:
            self.assertEqual(status.read_text().split()[2], 'Z')
        except FileNotFoundError:
            pass
