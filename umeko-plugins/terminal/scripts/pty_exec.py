"""Enter the Linux PTY shell, reporting chdir/exec failures on the launch pipe."""
import os
import signal
import stat
import sys


def main():
    if len(sys.argv) < 3 or not os.isatty(0) or not stat.S_ISFIFO(os.fstat(3).st_mode):
        os._exit(127)
    try:
        # Closing fd 3 on successful exec acknowledges startup to spawn_pty.
        os.set_inheritable(3, False)
        signal.signal(signal.SIGPIPE, signal.SIG_DFL)
        if getattr(sys, 'frozen', False):
            # Keep PyInstaller's private libraries out of the user's shell.
            original = os.environ.pop('LD_LIBRARY_PATH_ORIG', None)
            if original is None:
                os.environ.pop('LD_LIBRARY_PATH', None)
            else:
                os.environ['LD_LIBRARY_PATH'] = original
        os.chdir(sys.argv[1])
        os.execvp(sys.argv[2], sys.argv[2:])
    except OSError as exc:
        os.write(3, str(exc.errno).encode())
        os._exit(127)


if __name__ == '__main__':
    main()
