import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from .modules import body, parse, sha, stage_graph


class StaticGraphTest(unittest.TestCase):
    def test_source_parsed_without_execution(self):
        row = parse(
            b"import x from './one.js'; throw Error('not executed'); export default {home:x};"
        )
        self.assertEqual(row["imports"], ["./one.js"])
        self.assertEqual(row["exports"], ["home"])
        self.assertEqual(parse(b"function (")["error"], "AST_ERROR")

    def test_hash_and_module_completeness(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            assets = root / "scriptcheck/assets"
            assets.mkdir(parents=True)
            (root / "checked").mkdir()
            data = b"export default {home:()=>null}"
            digest = sha(data)
            (root / "checked" / digest).write_bytes(data)
            records = [
                {"hash": "m", "digest": digest, "status": "AST_PARSED", "imports": 0},
                {"hash": "bad", "status": "HTTP_404"},
                {
                    "hash": "nested",
                    "digest": digest,
                    "status": "AST_PARSED",
                    "imports": 1,
                },
            ]
            (root / "fetch.json").write_text(json.dumps(records))
            rows = {
                k: {
                    "imports": {"./one.js": k},
                    "id": k,
                    "status": "AST_PARSED",
                    "digest": digest,
                    "lang": "js",
                }
                for k in ["m", "bad", "nested"]
            }
            stage_graph(root, rows)
            self.assertEqual(list(json.loads((assets / "graph").read_text())), ["m"])
            self.assertEqual(rows["bad"]["status"], "IMPORT_UNRESOLVED")
            self.assertEqual(rows["nested"]["status"], "IMPORT_UNRESOLVED")
            with self.assertRaises(ValueError):
                body(root / "checked", "../unknown")
            (root / "checked" / digest).write_bytes(b"changed")
            with self.assertRaises(ValueError):
                body(root / "checked", digest)


class OfflineRunnerTest(unittest.TestCase):
    def test_no_ui_or_data_reset(self):
        from unittest.mock import patch

        from . import run

        calls = []
        record = {
            "id": "L01-S001",
            "api": 23,
            "digest": "digest1",
            "status": "HOME_EMPTY",
        }

        def adb(command, timeout):
            cmd = command[3:]
            calls.append(cmd)
            if cmd[:2] == ["shell", "getprop"]:
                return b"1" if cmd[-1] == "ro.kernel.qemu" else b"23"
            if cmd[:2] == ["exec-out", "run-as"]:
                return json.dumps(record).encode()
            return b""

        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "scriptcheck"
            assets = path / "assets"
            assets.mkdir(parents=True)
            (assets / "items").write_text("L01-S001 digest1\n")
            (assets / "graph").write_text(
                json.dumps({"L01-S001": {"digest": "digest1", "rule": "rule1"}})
            )
            args = [
                "run.py",
                tmp,
                "--serial",
                "emulator-5558",
                "--preinstalled",
                "--offline-modules",
                "--reverse",
            ]
            with (
                patch("sys.argv", args),
                patch.object(run.subprocess, "check_output", side_effect=adb),
                patch.object(run.time, "sleep"),
            ):
                run.main()
                args.append("--diagnose-parsers")
                with self.assertRaisesRegex(ValueError, "mode mismatch"):
                    run.main()
                record.update(mode="PARSER_DENIAL_DIAGNOSTIC", status="DIAGNOSTIC_ONLY")
                run.main()
            self.assertEqual(
                json.loads((path / "diagnostic.jsonl").read_text())["status"],
                "DIAGNOSTIC_ONLY",
            )
            self.assertEqual(
                json.loads((path / "offline.jsonl").read_text())["status"], "HOME_EMPTY"
            )
            self.assertEqual(
                json.loads((path / "offline.jsonl").read_text())["id"], "L01-S001"
            )
            self.assertTrue(any("startservice" in c and "reverse" in c for c in calls))
            self.assertFalse(any("clear" in c or "start" in c for c in calls))
