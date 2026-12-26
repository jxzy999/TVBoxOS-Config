import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from audit_tools.plugin_origins import extract
from audit_tools.recheck import android, origin_status, outcome


class PluginRecheck(unittest.TestCase):
    def test_class_scope_and_no_private_urls(self):
        data = extract(
            [
                b"  Class descriptor  : 'Lcom/github/catvod/spider/Test;'",
                b"      name          : 'homeContent'",
                b'   |00: const-string v1, "https://vod-fixture.org/" // string@22',
                b'   |02: const-string v2, "https://pan.quark.cn/" // string@23',
                b'   |04: const-string v3, "https://login-fixture.org/login?token=test" // string@24',
                b"  Class descriptor  : 'Lcom/other/Thing;'",
                b'   |06: const-string v4, "https://unrelated-fixture.org/" // string@33',
            ],
            ["Test", "Other"],
        )
        self.assertTrue(data["Test"]["seen"])
        self.assertFalse(data["Other"]["seen"])
        self.assertEqual(data["Test"]["methods"], {"homeContent"})
        self.assertEqual(data["Test"]["hosts"], {"https://vod-fixture.org/"})

    def test_distinguish_results(self):
        self.assertEqual(outcome({}), "启动后中断")
        self.assertEqual(outcome({"entry": "OK", "error": "TIMEOUT"}), "调用超时")
        self.assertEqual(
            outcome({"entry": "OK", "init": "OK", "search": "ROWS"}),
            "离线返回分类或列表",
        )
        self.assertEqual(origin_status({"config": {"status": "JSON"}}), "仅核外置配置")
        self.assertEqual(
            origin_status({"checks": [{}], "status": "RESPONSE"}), "原站有响应"
        )

    def test_no_substitution_of_evidence(self):
        sid = "L00-S001"
        config = {"id": sid, "phase": "config", "hash": "a", "config": "OK"}
        start = {"id": sid, "phase": "start"}
        runtime = {
            "id": sid,
            "phase": "runtime",
            "dep": "b",
            "hash": "a",
            "ms": 1,
            "entry": "OK",
            "init": "OK",
        }
        with TemporaryDirectory() as d:
            path = Path(d) / "events"

            def run(*rows):
                path.write_text("".join(json.dumps(r) + "\n" for r in rows))
                return android([path], {sid: ("a", "b")})

            for rows in (
                [config],
                [config, runtime],
                [config, start, dict(runtime, dep="old")],
                [config, start, dict(runtime, error="https://example.com")],
                [config, dict(start, id="drive")],
            ):
                with self.assertRaises(ValueError):
                    run(*rows)
            self.assertEqual(run(config, start)[1], {})
            counts, returned = run(config, start, start, runtime)
            self.assertEqual(counts[sid], 2)
            self.assertEqual(returned[sid]["entry"], "OK")
