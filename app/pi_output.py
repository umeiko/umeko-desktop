"""Read the Pi event spool in bounded batches on the Qt thread."""
import json
from collections import deque
from pathlib import Path
from tempfile import TemporaryDirectory


READ_BYTES = 512 * 1024
EVENTS_PER_TICK = 96
OUTPUT_FAILURE = 74
WAKE_HEADER = b"\0umeko-wake-v1\0"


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
        self.notifies = False
        self.may_have_more = False
        self._wake_tail = b""

    def wake_received(self, data):
        if self.notifies:
            return b"\0" in data
        # stdout may also contain diagnostics, and Qt can split the header.
        data = self._wake_tail + data
        self.notifies = WAKE_HEADER in data
        self._wake_tail = b"" if self.notifies else data[1 - len(WAKE_HEADER):]
        return self.notifies

    def read_chunk(self):
        """Read raw activation bytes before normal event framing begins."""
        return self._read()

    def _read(self):
        self.may_have_more = False
        # Observe the successor before reading. Otherwise the writer could
        # append to this segment between our EOF and the successor check.
        while True:
            current = self.path / str(self.segment)
            sealed = (self.path / str(self.segment + 1)).is_file()
            try:
                size = current.stat().st_size
                if size > self.offset:
                    with current.open("rb") as source:
                        source.seek(self.offset)
                        data = source.read(READ_BYTES)
                    self.offset += len(data)
                    # A full read can end exactly at a newline, with no
                    # partial line or queued event to signal the backlog.
                    self.may_have_more = sealed or len(data) == READ_BYTES or self.offset < size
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
        # Decide at dispatch time: an earlier event may have changed the session.
        for _ in range(EVENTS_PER_TICK):
            if not self.pending:
                break
            line = self.pending.popleft()
            if line.startswith(b'{"_umekoChunkSizes":['):
                line = self._unpack_delta(line)
            yield line

    def _unpack_delta(self, line):
        try:
            event = json.loads(line)
        except ValueError:
            return line
        if event.get("type") != "delta":
            return line
        text, sizes = event.get("text"), event["_umekoChunkSizes"]
        if (len(event) != 3 or not isinstance(text, str) or not isinstance(sizes, list) or not 2 <= len(sizes) <= 8
                or not all(type(n) is int and n > 0 for n in sizes) or sum(sizes) != len(text)):
            return line
        record = self.record
        if (record.phase == "running" and record.action == "prompt" and not record.terminal_clients
                and not getattr(record, "terminal_owned", False) and not getattr(record, "_plugin_policy", None)):
            return json.dumps({"type": "delta", "text": text}).encode()

        # Plugin and terminal observers need the original token-major signal order.
        chunks = []
        start = 0
        for size in sizes:
            chunks.append(json.dumps({"type": "delta", "text": text[start:start + size]}).encode())
            start += size
        # Leftovers count against the same tick limit as all other events.
        self.pending.extendleft(reversed(chunks[1:]))
        return chunks[0]

    def close(self):
        self.directory.cleanup()
