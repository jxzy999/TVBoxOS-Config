import gzip
import hashlib
import json
import unittest

from audit_tools.stage import sha

from . import bili_data
from .sources import Source


class MenuFiles(unittest.TestCase):
    def setUp(self):
        self.raw = json.dumps(
            {"class": [{"type_id": "自然", "type_name": "自然类"}], "cookie": "private"}
        ).encode()
        self.ext = "https://example.org/file.gz"
        self.source = Source(
            "L01-S001",
            "sites",
            dict(type=3, api="csp_Bili", ext={"json": self.ext, "cookie": "neither"}),
            "f" * 64,
        )

    def bind(self, blob):
        return dict(
            hash=self.source.digest,
            ref=sha(self.ext.encode()),
            body=sha(blob),
            size=len(blob),
            git=hashlib.sha1(f"blob {len(blob)}\0".encode() + blob).hexdigest(),
        )

    def test_matching_gzip_and_plain(self):
        for blob, kind in [(self.raw, "JSON"), (gzip.compress(self.raw), "GZIP_JSON")]:
            record = self.bind(blob)
            rule, fmt = bili_data.compile_snapshot(self.source, blob, record)
            self.assertEqual(fmt, kind)
            self.assertEqual(len(rule["class"]), 1)
            self.assertNotRegex(json.dumps(rule), r"cookie|private|http|neither")
            for field in ("hash", "ref", "body", "git", "size"):
                with self.assertRaises(ValueError):
                    bili_data.compile_snapshot(self.source, blob, dict(record, **{field: "bad"}))

    def test_bounds_and_no_generic_repair(self):
        a = gzip.compress(self.raw)
        for bad in (
            b"null",
            self.raw + b"}",
            a + a,
            a[:-1],
            b"\x1f\x8bxyz",
            gzip.compress(b" " * (bili_data.LIMIT + 1) + self.raw),
            a + b"trailing",
        ):
            with self.assertRaises(ValueError):
                bili_data.document(bad)

    def test_no_published_locations(self):
        table = json.loads(bili_data.BINDINGS.read_text())
        self.assertTrue(table)
        for sid, row in table.items():
            self.assertRegex(sid, r"^L\d{2}-S\d{3}$")
            for key in ("ref", "hash", "body"):
                self.assertRegex(row[key], r"^[a-f0-9]{64}$")
            self.assertLessEqual(row["size"], bili_data.LIMIT)
            self.assertFalse(set(row) - {"ref", "hash", "body", "size", "git"})
