"""Offline regression tests. No network, APK, executable plugin or real media required."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from audit_tools import release
from audit_tools.catalog_probe import parse
from audit_tools.live_probe import parse as playlist
from audit_tools.playback import check_log
from audit_tools.report import clean, collect_events
from audit_tools.stage import sha


class AuditTests(TestCase):
    def test_public_labels(self):
        self.assertEqual(clean("  =SUM(A3:A6)"), "'=SUM(A3:A6)")
        self.assertEqual(clean("站点 http://example.org/foo?token=hidden"), "站点 [地址已隐去]")
        self.assertNotIn("abc", clean("Cookie=abc"))
        self.assertNotIn("\n", clean("a\nb"))

    def test_data_not_mime(self):
        self.assertEqual(parse(b'{"list":[{"vod_id":"1","vod_name":"a"}]}', 1)[2][0][:2], ("1", "a"))
        body = b"<rss><list><video><id>2</id><name>x</name></video></list></rss>"
        self.assertEqual(parse(body, 0)[2][0][:2], ("2", "x"))
        with self.assertRaises(ValueError):
            parse(b"<!DOCTYPE rss><rss/>", 0)
        with self.assertRaises(ValueError):
            parse(b'{"list":false}', 1)

    def test_no_channels_from_html(self):
        self.assertEqual(playlist(b"<html>This is not a playlist</html>")["channels"], 0)
        self.assertEqual(playlist(b"#EXTM3U\n#EXTINF:-1,one\nhttps://example.org/item")["channels"], 1)

    def test_changed_config_and_missing_start(self):
        with TemporaryDirectory() as tmp:
            w = Path(tmp)
            f = w / "observations"
            row = dict(id="L01-S001", phase="config", hash="other")
            items = [("L01-S001", "sites", {}, "abc", dict(digest="xyz"))]
            f.write_text(json.dumps(row))
            with self.assertRaises(ValueError):
                collect_events(w, items, [f])
            row["hash"] = "abc"
            event = dict(row, phase="runtime", dep="xyz")
            f.write_text(json.dumps(row) + "\n" + json.dumps(event))
            with self.assertRaises(ValueError):
                collect_events(w, items, [f])

    def test_one_route_first_seen_and_no_code(self):
        item = dict(key="x", type=1, api="https://example.org/api", name="a")
        rows = [
            dict(id=sid, item=item, section="sites", hash=sid, response="same", checkedAt="test")
            for sid in ("a", "b")
        ]
        with patch.object(release, "candidates", return_value=rows):
            files, decisions, stats = release.build(Path("."))
            config = json.loads(files["config.json"])
            self.assertEqual(config["sites"], [item])
            self.assertEqual(config["parses"], [])
            self.assertEqual(stats["videos"], 2)
            self.assertEqual(len(config["lives"]), 1)
            self.assertEqual(decisions["b"]["representative"], "a")
            with self.assertRaises(ValueError):
                release.build(Path("."), approvals={})
            with self.assertRaises(ValueError):
                release.build(Path("."), approvals={"a": dict(hash="wrong")})
            with self.assertRaises(ValueError):
                release.build(Path("."), approvals={"unknown": {}})

    def test_verify_real_progress(self):
        now = datetime.now(UTC)
        t = int((now - timedelta(minutes=1)).timestamp() * 1000)
        begin = now - timedelta(minutes=2)
        video = dict(
            type="video_sample",
            rendered=1,
            epoch=1,
            elapsedMs=1000,
            positionMs=1200,
            state="ready",
            playing=True,
        )
        rows = [
            dict(type="playback_start", live=False, engine="exo", t=t),
            dict(type="first_frame"),
            video,
            dict(video, elapsedMs=32000, positionMs=32000, rendered=400),
            dict(type="playback_end"),
        ]

        def valid(seq, live=False, upstream=begin):
            data = "\n".join(json.dumps(dict(player=1, run="run1", **e)) for e in seq).encode()
            proof = dict(run="run1", player=1, logSha256=sha(data))
            return check_log(data, proof, live, upstream, now)

        self.assertTrue(valid(rows))
        self.assertFalse(valid(rows, live=True))
        self.assertFalse(valid(rows, upstream=now))
        self.assertFalse(valid(rows[:-1]))
        self.assertFalse(valid(rows[:1] + rows[2:]))
        self.assertFalse(valid([dict(rows[0], sampleId="sample")] + rows[1:]))
        for error in ["seek", "player_error", "load_error", "codec_error"]:
            self.assertFalse(valid(rows[:3] + [dict(type=error)] + rows[3:]))
        for changes in [
            dict(rendered=1),
            dict(playing=False),
            dict(positionMs=4000),
            dict(elapsedMs=2000),
            dict(epoch=2),
        ]:
            self.assertFalse(valid(rows[:3] + [dict(rows[3], **changes), rows[-1]]))
