"""Read the Pi event spool in bounded batches on the Qt thread."""
from collections import deque
from pathlib import Path
from tempfile import TemporaryDirectory


READ_BYTES = 512 * 1024
EVENTS_PER_TICK = 96
OUTPUT_FAILURE = 74


class PiOutput:
    def __init__(self, record):
        self.record = record
        self.directory = TemporaryDirectory(prefix="umeko-pi-", ignore_cleanup_errors=True)
        self.path = Path(self.directory.name)
        self.segment = self.offset = 0
        self.pending = deque()
        self.partial = bytearray()
        self.exit_code = None
        self.read_failed = False

    def _read(self):
        # Observe the successor before reading. Otherwise the writer could
        # append to this segment between our EOF and the successor check.
        while True:
            current = self.path / str(self.segment)
            sealed = (self.path / str(self.segment + 1)).is_file()
            try:
                if current.stat().st_size > self.offset:
                    with current.open("rb") as source:
                        source.seek(self.offset)
                        data = source.read(READ_BYTES)
                    self.offset += len(data)
                    return data
            except FileNotFoundError:
                return b""
            if not sealed:
                return b""
            current.unlink()
            self.segment += 1
            self.offset = 0

    def fill(self):
        data = self._read()
        if not data:
            return False
        first, *lines = data.split(b"\n")
        self.partial.extend(first)
        if lines:
            self.pending.append(self.partial)
            self.pending.extend(lines[:-1])
            self.partial = bytearray(lines[-1])
        return True

    def take(self):
        return [self.pending.popleft() for _ in range(min(EVENTS_PER_TICK, len(self.pending)))]

    def close(self):
        self.directory.cleanup()
