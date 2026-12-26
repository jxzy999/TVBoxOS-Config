import json
import unittest
from datetime import datetime
from pathlib import Path

from . import android_replay, pipeline, universal


class ReplayTests(unittest.TestCase):
    def test_per_player_timing_and_crash(self):
        rule = universal.create("测试", "https://example.org/cms", search=False)
        row = next(r for r in pipeline.reference().values() if r["id"] == "L05-S013")
        events = row["android"]["events"]
        at = int(datetime.fromisoformat(events[0]["at"]).timestamp() * 1000)
        at2 = int(datetime.fromisoformat(events[-1]["at"]).timestamp() * 1000)
        session = dict(type="session", app="1.1.5", api=23, model="sdk_demo", t=at, run="A")
        first = dict(type="first_frame", decoder="test", run="A", player=2, t=at2 + 1000)
        sample = dict(first, type="video_sample", t=at2 + 2000, positionMs=200, playing=True, rendered=8)

        def check(*log, trace=events):
            return android_replay.summarize(rule, row, trace, log)["status"]

        self.assertEqual(check(session, first, sample), "PASS")
        for tail in (
            [sample],
            [first, dict(sample, player=1)],
            [first, dict(sample, positionMs=0)],
            [first, sample, dict(session, type="player_error")],
            [first, sample, session],
        ):
            self.assertEqual(check(session, *tail), "INCOMPLETE")
        self.assertEqual(check(session, first, sample, trace=events[:-1]), "INCOMPLETE")

    def test_no_missing_evidence(self):
        records = json.loads((Path(pipeline.BASE) / "android-gate.json").read_bytes())
        self.assertEqual(len(records), 2)
        for record in records:
            self.assertEqual(record["status"], "PASS")
            self.assertEqual(record["stages"], ["config", "home", "batch", "detail", "playlist", "segment"])
            self.assertGreater(record["rendered"], 1)
            self.assertGreater(record["positionMs"], 0)
            self.assertFalse(record["errors"])
