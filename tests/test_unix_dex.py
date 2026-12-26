import struct
import unittest
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory

from audit_tools.unix_dex import declarations, inspect, sha


def fixture():
    data = bytearray(112)
    data[:8] = b"dex\n035\0"
    data.extend(bytes(8 + 4 + 8 + 32))
    for offset, count, start in [
        (56, 2, 112),
        (64, 1, 120),
        (88, 1, 124),
        (96, 1, 132),
    ]:
        struct.pack_into("<II", data, offset, count, start)
    struct.pack_into("<I", data, 128, 1)
    struct.pack_into("<I", data, 156, len(data))
    data.extend(bytes([0, 0, 0, 1, 0, 1, 0]))
    for i, value in enumerate([b"Lcom/github/catvod/spider/Foo;", b"homeContent"]):
        struct.pack_into("<I", data, 112 + 4 * i, len(data))
        data.extend(bytes([len(value)]) + value + b"\0")
    struct.pack_into("<III", data, 32, len(data), 112, 0x12345678)
    return data


class UnixDex(unittest.TestCase):
    def test_class_filter(self):
        self.assertEqual(declarations(fixture(), {"Foo"}), {"Foo": {"homeContent"}})
        self.assertEqual(declarations(fixture(), {"Bar"}), {})

    def test_no_malformed_file(self):
        dex = fixture()
        struct.pack_into("<I", dex, 156, len(dex) + 5)
        for raw in [b"junk", dex, dex[:-1]]:
            with self.assertRaises(ValueError):
                declarations(raw, {"Foo"})

    def test_archive_identity(self):
        with TemporaryDirectory() as d:
            p = Path(d) / "a.jar"
            with zipfile.ZipFile(p, "w") as z:
                z.writestr("classes.dex", fixture())
            with self.assertRaises(ValueError):
                inspect(p, "wrong", {"Foo"})
            self.assertEqual(
                inspect(p, sha(p.read_bytes()), {"Foo"}), {"Foo": {"homeContent"}}
            )
