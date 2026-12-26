import ast
import json
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from audit_tools.stage import sha
from player import py_schedule as sc

from . import schedule, sources, watch

BASE = "https://live.example.org"
HLS = "https://video.example.org/r1.m3u8"


class ScheduleTests(unittest.TestCase):
    def setUp(self):
        a = patch.object(sc, "HOST", sha(b"live.example.org"))
        b = patch.object(sc, "MEDIA", sha(b"video.example.org"))
        a.start()
        b.start()
        self.addCleanup(a.stop)
        self.addCleanup(b.stop)
        self.rule = sc.create(BASE)
        self.feed = dict(room_id=17, status="online", stream_url=HLS)
        self.signal = dict(self.feed, is_current=True)
        self.match = dict(
            home_team="Alpha", away_team="Beta", archor=self.feed, archors=[self.feed], status="live"
        )
        self.detail = dict(room_info=dict(room_id=17, broadcast_status="live"), signals=[self.signal])

        def call(url):
            self.assertTrue(url.startswith(BASE + "/api/v1/"))
            data = self.detail if "/room/" in url else [self.match]
            return json.dumps(dict(code=200, data=data)).encode()

        self.client = Mock()
        self.client.scoped.return_value = call
        self.draft = schedule.draft(self.rule, "示例")
        self.sp = schedule.spider(self.draft, self.client)
        self.client.scoped.assert_called_once_with({BASE}, web=True)

    def listed(self):
        return self.sp.categoryContent("1", 1, False, {})["list"]

    def test_selection_uses_live_official_and_current_room_only(self):
        ast.parse(Path(sc.__file__).read_text(), feature_version=(3, 8))
        self.assertEqual(len(self.sp.homeContent(False)["class"]), 3)
        self.assertEqual(len(self.listed()), 1)
        with self.assertRaises(ValueError):
            self.sp.playerContent("x3_live", "17", [])
        self.assertEqual(self.sp.detailContent(["17"])["list"][0]["vod_play_url"], "直播$17")
        self.assertEqual(self.sp.playerContent("x3_live", "17", [])["url"], HLS)
        for change in [
            dict(is_current=False),
            dict(room_id=7),
            dict(stream_url=HLS.replace("r1", "r2")),
            dict(status="offline"),
        ]:
            self.detail["signals"] = [dict(self.signal, **change)]
            self.assertFalse(self.sp.detailContent(["17"])["list"])
            with self.assertRaises(ValueError):
                self.sp.playerContent("x3_live", "17", [])

    def test_omit_redirects_signed_candidates_and_inactive_matches(self):
        self.match["status"] = "upcoming"
        self.assertFalse(self.listed())
        self.match["status"] = "live"
        for url in (
            HLS + "?t=1",
            HLS.replace("https:", "http:"),
            HLS.replace("video", "other"),
            "file:///media.m3u8",
            HLS.replace("r1", "../r1"),
        ):
            self.feed["stream_url"] = url
            self.assertFalse(self.listed())
        with self.assertRaises(ValueError):
            schedule.spider(dict(self.draft, searchable=1), self.client)
        with self.assertRaises(ValueError):
            sc.validate(dict(self.rule, origin="https://unreviewed.org"))

    def test_watch_runs_typed_rule_only(self):
        src = sources.Source("L01-S001", "sites", self.draft, "1" * 64)
        with patch.object(
            watch, "display", return_value=dict(mediaHash="f" * 64, play=dict(status="RENDERED"))
        ) as display:
            row = watch.play(src, self.client, item=1)
        self.assertEqual(row["status"], "RENDERED")
        self.assertEqual(display.call_args.args[0], HLS)
        self.assertNotIn("example", json.dumps(row))
        self.assertIsNone(schedule.compile_rule(src, {}))
