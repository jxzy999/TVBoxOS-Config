"""Offline script verification and conservative supplemental records."""

import json
import os
import tempfile
import unittest
from pathlib import Path

from . import checkpoint, history, pending, python_trial, script_trial, sources


class ScriptTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.out = Path(d.name)
        self.s = sources.Source(
            "L05-S023",
            "sites",
            dict(type=3, api="unused", name="测试", ext="https://example.org/story.js"),
            "a" * 64,
            dep=dict(state="HTTP_404"),
        )

    def test_missing_is_not_failed_site(self):
        family, stages, rule = script_trial.replay(
            self.s, pending.Offline([self.out]), self.out, self.out, ext=b"var rule = {}"
        )
        self.assertIsNone(rule)
        self.assertEqual("dependency.missing", family)
        self.assertEqual("NO_LOADER", stages["detail"]["status"])
        self.assertEqual("SKIPPED", stages["play"]["status"])
        with self.assertRaises(ValueError):
            script_trial.replay(self.s, object(), self.out, self.out)
        with self.assertRaises(ValueError):
            script_trial._missing("OK")

    def test_reject_unreviewed_code_and_guest_fields(self):
        with self.assertRaises(ValueError):
            python_trial.trial(b"print('changed')")
        for row in (
            {"status": "OK", "url": "private"},
            {"status": "OPEN"},
            {"status": "OK", "classes": True},
        ):
            with self.assertRaises(ValueError):
                python_trial.validate({"entry": row})
        row = {"entry": {"status": "OK"}, "home": {"classes": 8, "status": "LOCAL_MENU"}}
        self.assertEqual(row, python_trial.validate(row))

    def test_secondary_result_does_not_change_adaptation(self):
        queue = dict.fromkeys(pending.FIELDS, "")
        queue.update(id=self.s.id, hash=self.s.digest)
        history._write(self.out / pending.QUEUE, pending.FIELDS, [queue])
        d = dict.fromkeys(history.DECISION, "")
        d.update(id=self.s.id, hash=self.s.digest, decision="待适配")
        history._write(self.out / history.TABLE, history.DECISION, [d])
        row = checkpoint.observation(
            self.s, "html.public", "离线重放", {"home": {"status": "OK"}}, "网页", rule={"v": 1}
        )
        other = dict(row, supplement=True, adapter="python.js", reason="脚本")
        with self.assertRaises(ValueError):
            checkpoint.archive(self.out, "001-secondary", [other])
        checkpoint.archive(self.out, "001-primary", [row])
        before = {f: (self.out / f).read_bytes() for f in [history.TABLE, pending.QUEUE, checkpoint.PROGRESS]}
        checkpoint.archive(self.out, "002-secondary", [other])
        self.assertEqual(before, {f: (self.out / f).read_bytes() for f in before})
        self.assertEqual(2, len(history._read(self.out / history.HISTORY)[1]))

    @unittest.skipUnless(os.environ.get("X3_PROXY_SNAPSHOT"), "private Python plugin snapshot not supplied")
    def test_reviewed_python_spider(self):
        f = Path(os.environ["X3_PROXY_SNAPSHOT"]) / "deps" / python_trial.REVIEWED
        if not f.is_file():
            self.skipTest("No local Python script")
        data = python_trial.trial(f.read_bytes())
        self.assertEqual(data["home"]["status"], "LOCAL_MENU")
        self.assertEqual(data["home"]["classes"], 11)
        self.assertGreater(data["search"]["requests"], 0)
        self.assertEqual(data["detail"]["status"], "NO_ID")
        self.assertNotIn("http", json.dumps(data))
