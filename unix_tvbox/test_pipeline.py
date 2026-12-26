"""Rule compiler, public input, evidence binding and incremental behavior."""

import csv
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from audit_tools.stage import sha

from . import pipeline, promote, sources, universal
from .http import Fixtures


def success(rule):
    row = next(r for r in pipeline.reference().values() if r["id"] == "L05-S013")
    site = universal.compile_site(rule)
    return dict(
        row,
        wire=dict(row["wire"], apiHash=sha(site["api"].encode())),
        android=dict(
            row["android"], siteHash=universal.fingerprint(site), ruleHash=universal.fingerprint(rule)
        ),
    )


class FlowTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.name = "测试云端目录"
        self.api = "https://public.example.org/api.php/provide/vod/"
        self.rule = universal.create(self.name, self.api)
        self.site = dict(name=self.name, api=self.api, type=1)
        self.input = self.root / "tvbox.json"
        self.input.write_text(json.dumps({"sites": [self.site]}))
        self.state = self.root / "history"
        for name in ("socket.getaddrinfo", "socket.socket.connect"):
            guard = patch(name, side_effect=AssertionError("unexpected network"))
            guard.start()
            self.addCleanup(guard.stop)

    def test_native_and_plugin_share_schema_no_code(self):
        plugin = dict(self.site, type=3, api="csp_HBcms10CAT", ext=self.api, jar="private.jar")
        self.assertEqual(universal.convert(plugin), (self.rule, ""))
        for spec in (
            dict(plugin, api="csp_Other"),
            dict(plugin, proxy=True),
            dict(plugin, token="private"),
            dict(self.site, api="http://localhost/"),
            dict(self.site, api=self.api + "?key=secret"),
            dict(self.site, api="https://pan.quark.cn/vod"),
            dict(self.site, playUrl=self.api),
        ):
            self.assertIsNone(universal.convert(spec)[0])
        for bad in (
            dict(self.rule, code="ignore"),
            dict(self.rule, version=True),
            dict(self.rule, operations=dict(self.rule["operations"], play="eval")),
        ):
            with self.assertRaises(ValueError):
                universal.compile_site(bad)
        self.assertEqual(universal.compile_site(self.rule)["searchable"], 0)
        own = self.root / "own.json"
        own.write_text(
            json.dumps({"version": 1, "rules": [self.rule, {"name": self.name, "endpoint": self.api}]})
        )
        records = list(universal.own(own))
        self.assertEqual(records[0].digest, records[1].digest)
        self.assertEqual(universal.convert(records[0].item)[0], self.rule)

    def test_relative_urls_in_remote_multi_repository(self):
        target = "https://config.example.org/q/head.json"
        docs = {
            target: {"urls": [{"url": "leaf.json"}]},
            target.replace("head", "leaf"): {"sites": [self.site]},
        }
        for url, doc in docs.items():
            (self.root / (sha(url.encode()) + ".bin")).write_text(json.dumps(doc))
        loaded, lines = sources.load(target, Fixtures(self.root))
        self.assertEqual(loaded[0].item, self.site)
        self.assertEqual(len(lines), 1)

    def test_app_required_and_bound_to_this_rule_and_sample(self):
        r = success(self.rule)

        def gate(rule=self.rule, app=r["android"], wire=r["wire"], proof=r):
            return pipeline.gate(rule, proof, wire, app)

        self.assertEqual(gate(), "")
        self.assertTrue(gate(wire=None))
        self.assertTrue(gate(app=None))
        self.assertTrue(gate(rule=dict(self.rule, name="modified")))
        self.assertTrue(gate(proof=dict(r, proxy=dict(r["proxy"], declared=True))))
        for field in ("mediaHash", "hash", "scenario", "siteHash", "ruleHash", "status", "app"):
            self.assertTrue(gate(app=dict(r["android"], **{field: "old"})))
        self.assertTrue(gate(app=dict(r["android"], rendered=0)))
        self.assertTrue(gate(app=dict(r["android"], stages=["config", "home"])))

    def command(self, name, *extra):
        out = self.root / name
        with redirect_stdout(io.StringIO()):
            pipeline.cli(["--input", str(self.input), "--out", str(out), "--state", str(self.state), *extra])
        return json.loads((out / "conversion.json").read_bytes())

    def test_cached_success_no_retest_same_dates_and_no_implicit_push(self):
        source = sources.load(self.input, Fixtures(self.root))[0][0]
        row = success(self.rule)
        row.update(hash=source.digest, id=source.id)
        for k in ("wire", "android"):
            row[k]["hash"] = source.digest
        with (
            patch.object(pipeline, "linux", return_value=row) as test,
            patch.object(promote, "promote_sites", return_value={"changed": True}) as pub,
        ):
            self.assertEqual(self.command("first", "--online")["ready"], 1)
            pub.assert_not_called()
            self.assertTrue(self.command("next", "--online", "--push")["published"])
            self.assertEqual(test.call_count, 1)
            self.assertEqual(pub.call_count, 1)
            self.assertEqual(
                (self.root / "first/核验表.csv").read_bytes(), (self.root / "next/核验表.csv").read_bytes()
            )
            with patch.object(
                pipeline.patrol,
                "failures",
                return_value={pipeline.patrol.site_uid(universal.compile_site(self.rule))},
            ):
                self.assertEqual(self.command("stale", "--reuse-only")["ready"], 0)
            self.input.write_text(json.dumps({"sites": [dict(self.site, searchable=0)]}))
            self.assertEqual(self.command("changed", "--reuse-only")["ready"], 0)

    def test_unreviewed_and_drive_entries_still_accounted_for(self):
        self.input.write_text(
            json.dumps(
                {
                    "sites": [
                        self.site,
                        dict(name="夸克网盘", api="csp_Pan", type=3),
                        dict(name="插件", api="csp_U", type=3),
                    ]
                }
            )
        )
        with patch.object(promote, "promote_sites") as pub:
            report = self.command("missing", "--reuse-only", "--push")
            self.assertEqual(report["decisions"], {"待适配": 1, "网盘单列": 1, "暂缓": 1})
            pub.assert_not_called()
        with (self.root / "missing/核验表.csv").open(encoding="utf-8-sig") as file:
            self.assertEqual(len(list(csv.DictReader(file))), 3)

    def test_targeted_one_id_keeps_unseen_decisions_and_never_publishes(self):
        from . import history
        ledger = self.root / "ledger"
        a = sources.Source("L05-S100", "sites", self.site, "a"*64)
        b = sources.Source("L05-S101", "sites", self.site, "b"*64)
        third = sources.Source("L05-S102", "sites", self.site, "c"*64)
        initial = [dict.fromkeys(history.DECISION, "") | dict(id=x.id, hash=x.digest,
                   decision="待适配" if x is not third else "验收通过") for x in (a,b,third)]
        history.update(ledger, [], initial)
        row = success(self.rule)
        row.update(hash=a.digest, id=a.id)
        for k in ("wire", "android"):
            row[k]["hash"] = a.digest
        with patch.object(pipeline, "inputs", return_value=([a,b,third], [], {"sites":3})), \
             patch.object(pipeline, "linux", return_value=row) as test, \
             patch.object(promote, "promote_sites") as pub:
            report = self.command("targeted", "--online", "--snapshot", str(self.root),
                                  "--ledger", str(ledger), "--entry", a.id)
            self.assertEqual(test.call_count, 1)
            self.assertEqual(report["targeted"], 1)
            self.assertEqual(report["freshLinuxAttempts"], [a.id])
            self.assertEqual(report["freshAndroidPass"], [])  # historical sample, not a new replay
            self.assertEqual(history._read(ledger / history.TABLE)[1][1:], initial[1:])
            pub.assert_not_called()
            before = (ledger / history.TABLE).read_bytes()
            with self.assertRaisesRegex(ValueError, "尚未验收"):
                self.command("old", "--online", "--snapshot", str(self.root), "--ledger", str(ledger), "--entry", third.id)
            self.assertEqual((ledger / history.TABLE).read_bytes(), before)
            with self.assertRaises(SystemExit):
                self.command("unsafe", "--online", "--snapshot", str(self.root), "--ledger", str(ledger),
                             "--entry", b.id, "--push")
            pub.assert_not_called()
