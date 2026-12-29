"""Exercise table-check through the packaged native helper, without Excel."""
import os
from pathlib import Path
from struct import pack, pack_into
from tempfile import TemporaryDirectory
import unittest

from app.local_capabilities import request_assets


def workbook(*, blank=False, password=False):
    # CFB v4, one FAT sector, one directory sector, one normal Workbook sector.
    size = 4096
    end = 0xfffffffe
    free = 0xffffffff
    data = bytearray(4 * size)
    data[:8] = bytes.fromhex("d0cf11e0a1b11ae1")
    pack_into("<5H", data, 24, 0x3e, 4, 0xfffe, 12, 6)
    pack_into("<9I", data, 40, 1, 1, 1, 0, size, end, 0, end, 0)
    pack_into("<109I", data, 76, 0, *([free] * 108))
    data[size:2*size] = b"\xff" * size
    pack_into("<III", data, size, 0xfffffffd, end, end)
    for index, (name, kind, start, length) in enumerate([
        ("Root Entry", 5, end, 0), ("bOoK", 2, 2, size)
    ]):
        offset = 2 * size + 128 * index
        raw = (name + "\0").encode("utf-16-le")
        data[offset:offset+len(raw)] = raw
        pack_into("<HBBIII", data, offset + 64, len(raw), kind, 1, free, free, 1 if not index else free)
        pack_into("<IQ", data, offset + 116, start, length)

    def record(code, payload=b""):
        return pack("<HH", code, len(payload)) + payload

    def bof(kind):
        return record(0x809, pack("<HHHHII", 0x600, kind, 0xdbb, 1996, 0, 6))

    eof = record(10)
    prefix = bof(5) + (record(47, bytes(6)) if password else b"")
    sheet = record(0x85, pack("<I", len(prefix) + 13 + len(eof)) + b"\0\0\1\0S")
    cell = record(0x203, pack("<HHHd", 0, 0, 0, 42.0))
    stream = prefix + sheet + eof + bof(16) + (b"" if blank else cell) + eof
    data[3*size:3*size+len(stream)] = stream
    return data


class NativeXlsTests(unittest.TestCase):
    def setUp(self):
        exe = "umeko-local-capabilities.exe" if os.name == "nt" else "umeko-local-capabilities"
        binary = Path(__file__).resolve().parents[1] / "build" / "local-capabilities" / exe
        if not binary.is_file():
            self.skipTest("native local capabilities helper is not built")

    def check_table(self, data):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "sample.XLS"
            path.write_bytes(data)
            return request_assets(Path(__file__).resolve().parents[1], root / "assets",
                                  "table-check", path=str(root / "home"), paths=[str(path)], timeout=10)

    def test_numeric_workbook(self):
        self.assertTrue(self.check_table(workbook())["ok"])

    def test_blank_sheet(self):
        with self.assertRaisesRegex(ValueError, "这个文件是空的"):
            self.check_table(workbook(blank=True))

    def test_password(self):
        with self.assertRaisesRegex(ValueError, "这个表格已加密"):
            self.check_table(workbook(password=True))

    def test_truncated(self):
        with self.assertRaisesRegex(ValueError, "这个表格文件已损坏"):
            self.check_table(workbook()[:-5])
