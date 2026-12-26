import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from . import site_index as idx


class SiteIndexTest(unittest.TestCase):
    def test_java_parity_and_missing_fields(self):
        row = dict(type="3", name=" 🍓糯米┃秒播 ", key="糯米", api="csp_NmyswvGuard")
        self.assertEqual(idx.identifier(row), "e4f4cea2de92cefd0f8e4139")
        self.assertEqual(idx.identifier(row), idx.identifier(dict(row, type=3, ext="not included")))
        self.assertNotEqual(idx.identifier(row), idx.identifier(dict(row, name="另一条")))
        self.assertIsNone(idx.identifier(dict(row, api="a\0b")))
        self.assertIsNone(idx.identifier(dict(row, key="")))
        self.assertIsNone(idx.identifier(dict(row, type=True)))
        self.assertIsNone(idx.identifier(dict(row, name="😊" * 4097)))

    def test_crosswalk_retains_duplicate_candidates_and_redacts_labels(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            out = Path(tmp) / "index.csv"
            row = dict(key="隐私", type=1, api="https://example.org/")
            path.write_text(json.dumps(dict(sites=[row, dict(row, ext="private"), {}])))
            stdout = io.StringIO()
            args = [str(path), "--output", str(out)]
            with contextlib.redirect_stdout(stdout):
                idx.main(args)
            self.assertEqual(
                json.loads(stdout.getvalue()), dict(mapped=2, skipped=1, tags=1, unique=0, ambiguous=1)
            )
            tag = idx.identifier(row)
            self.assertEqual(out.read_text(), f"siteId,id\n{tag},L01-S001\n{tag},L01-S002\n")
            self.assertEqual(out.stat().st_mode & 0o777, 0o600)
            with self.assertRaises(FileExistsError):
                idx.main(args)
            path.write_text(json.dumps(dict(urls=[dict(url="https://example.org/config.json")])))
            with self.assertRaisesRegex(ValueError, "snapshot"):
                idx.main(args)
