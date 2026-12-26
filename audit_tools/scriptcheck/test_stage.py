"""python3 -m unittest audit_tools.scriptcheck.test_stage"""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from .stage import stage


class StageTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "deps").mkdir()
        self.urls = {}
        self.packages = []

    def add_script(self, suffix, data, ids):
        name = "entry." + suffix
        self.urls[name] = ids
        digest = hashlib.sha256(data).hexdigest()
        (self.root / "deps" / digest).write_bytes(data)
        self.packages.append(
            dict(ids=ids, state="SCRIPT", digest=digest, urlSha=hashlib.sha256(name.encode()).hexdigest())
        )
        (self.root / "packages.json").write_text(json.dumps(self.packages))
        (self.root / "jars.json").write_text(json.dumps(self.urls))
        return digest

    def test_byte_identity_and_python_not_run(self):
        data = "export const a='字幕';\r\n".encode()
        digest = self.add_script("js", data, ["L01-S001", "L02-S007"])
        self.add_script("py", b"raise AssertionError('must not run')\n", ["L01-S002"])
        stage(self.root)
        out = self.root / "scriptcheck"
        self.assertEqual((out / "assets" / digest).read_bytes(), data)
        self.assertEqual(
            (out / "assets/items").read_text().splitlines(), ["L01-S001 " + digest, "L02-S007 " + digest]
        )
        self.assertEqual(json.loads((out / "python.jsonl").read_text())["status"], "AST_PARSED")

    def test_bad_python_syntax(self):
        self.add_script("py", b"def missing(:", ["L05-S002"])
        stage(self.root)
        self.assertEqual(
            json.loads((self.root / "scriptcheck/python.jsonl").read_text())["status"], "AST_ERROR"
        )

    def test_digest_mismatch(self):
        digest = self.add_script("js", b"let a = 1;", ["L01-S001"])
        (self.root / "deps" / digest).write_bytes(b"changed")
        with self.assertRaises(ValueError):
            stage(self.root)
