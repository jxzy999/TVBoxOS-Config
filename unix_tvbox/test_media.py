"""Offline integration tests. Run python3 -m unittest unix_tvbox.test_media -v."""

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from unix_tvbox import media

BASE = "https://example.org/"
MASTER = b"""#EXTM3U
#EXT-X-STREAM-INF:BANDWIDTH=5000000
high.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=300000
low/index
"""
MEDIA = b"#EXTM3U\n#EXT-X-TARGETDURATION:1\n#EXTINF:1,\npart.ts\n"


def fixtures():
    """Generate a silent moving pattern and standalone 1 s TS segments, all in memory after return."""
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        cmd = [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=160x90:rate=12:duration=4",
            "-an",
            "-c:v",
            "libx264",
            "-threads",
            "1",
            "-preset",
            "ultrafast",
            "-bf",
            "0",
            "-g",
            "12",
            "-sc_threshold",
            "0",
        ]
        subprocess.run([*cmd, "sample.mp4"], cwd=tmp, check=True, timeout=15)
        subprocess.run(
            [
                *cmd,
                "-hls_time",
                "1",
                "-hls_flags",
                "independent_segments",
                "-hls_playlist_type",
                "vod",
                "index.m3u8",
            ],
            cwd=tmp,
            check=True,
            timeout=15,
        )
        data = {BASE + "low/" + path.name: path.read_bytes() for path in folder.glob("*.ts")}
        data[BASE + "low/index"] = (folder / "index.m3u8").read_bytes()
        data[BASE + "master"] = MASTER
        data[BASE + "clip"] = (folder / "sample.mp4").read_bytes()
        return data


class PolicyTest(unittest.TestCase):
    def test_independent_points_never_skip_encryption_or_cross_origin_checks(self):
        for tail, expected in [
            (b'#EXT-X-KEY:METHOD=AES-128,URI="a"\n', "ENCRYPTED"),
            (b"#EXTINF:1,\nhttps://other.example.com/child.ts\n", "CROSS_ORIGIN"),
            (b"#EXT-X-BYTERANGE:50@30\n", "UNSUPPORTED_HLS"),
        ]:
            fetch = Mock(return_value=MEDIA + b"#EXT-X-DISCONTINUITY\n" + tail)
            result = media.points(BASE + "list.m3u8", fetch)
            self.assertEqual(result["manifest"]["status"], expected)
            self.assertFalse(result["points"])
            self.assertEqual(fetch.call_count, 1)

    def test_checked_image_preamble_does_not_accept_jpeg_or_scrambled_video(self):
        prefix = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + bytes(16) + b"\xff\xd9"
        data = (bytes([0x47, 0, 0, 0x10]) + bytes(184)) * 3
        self.assertEqual(media._segment(prefix + data), len(prefix))
        for payload in (prefix, prefix + data[:-1], prefix + bytes(1024) + data, b"unknown" + data):
            with self.assertRaises(media._Stop):
                media._segment(payload)
        with self.assertRaisesRegex(media._Stop, "ENCRYPTED"):
            media._segment(prefix + data + bytes([0x47, 0, 0, 0x90]) + data[4:188])

    def test_manifest_mode_and_denied_segment(self):
        data = MEDIA + b"#EXTINF:1,\nsecond.ts\n"
        fetch = Mock(return_value=data)
        result = media.points(BASE + "list", fetch, decode=False)
        self.assertEqual(result["manifest"]["count"], 2)
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(result["points"], [])
        denied = ValueError()
        denied.status = "HTTP_403"
        fetch = Mock(side_effect=[data, denied])
        result = media.points(BASE + "list", fetch)
        self.assertEqual(result["points"], [dict(index=0, status="HTTP_403")])
        self.assertEqual(fetch.call_count, 2)

    def test_master_fetches_only_one_playlist_and_no_segments(self):
        responses = {BASE + "master": MASTER, BASE + "low/index": MEDIA}
        fetch = Mock(side_effect=lambda url, limit: responses[url])
        result = media.check(BASE + "master", fetch)
        self.assertEqual([c.args[0] for c in fetch.call_args_list], list(responses))
        self.assertEqual(result["manifest"]["variants"], 2)
        self.assertEqual(result["manifest"]["count"], 1)
        self.assertEqual(result["play"]["status"], "NOT_REQUESTED")
        self.assertNotIn(BASE, json.dumps(result))

    def test_no_direct_segment_download_in_manifest_mode(self):
        fetch = Mock()
        for url in (BASE + "x.ts", BASE + "clip.mp4"):
            self.assertEqual(media.check(url, fetch)["manifest"]["status"], "NOT_HLS")
        fetch.assert_not_called()

    def test_rejects_untrusted_input_before_fetch(self):
        fetch = Mock()
        for url in (
            "file:///local.ts",
            "http://127.0.0.1/v",
            "http://[::1]/v",
            "https://example.local/a",
            BASE + "secret.ts?token=secret",
            "https://me:secret@example.org/a",
            "https://pan.baidu.com/a",
            BASE + "music/list.m3u8",
            BASE + "login/x",
        ):
            self.assertEqual(media.check(url, fetch, decode=True)["manifest"]["status"], "RESTRICTED")
        self.assertEqual(media.check(BASE, fetch, decode="false")["manifest"]["status"], "INVALID_MODE")
        for seconds in (True, 0, -1, 123456789, 1.5):
            self.assertEqual(media.check(BASE, fetch, seconds, True)["manifest"]["status"], "INVALID_SECONDS")
        fetch.assert_not_called()

    def test_all_references_checked_before_sampling(self):
        for extra in (
            b'#EXT-X-KEY:METHOD=AES-128,URI="key"\n',
            b'#EXT-X-SESSION-KEY:METHOD=SAMPLE-AES,URI="key"\n',
            b'#EXT-X-MAP:URI="init"\n',
            b"#EXT-X-BYTERANGE:1024@0\n",
            b"#EXTINF:1,\nhttps://cdn.example.org/untrusted.ts\n",
            b"#EXTINF:1,\npart.ts?auth=a\n",
            b"#EXTINF:1,\nfile:///not-allowed\n",
            b"#EXTINF:2,\n",
        ):
            fetch = Mock(return_value=MEDIA + extra)
            result = media.check(BASE + "input", fetch, decode=True)
            self.assertNotEqual(result["manifest"]["status"], "OK")
            self.assertEqual(result["play"]["frames"], 0)
            fetch.assert_called_once()

    def test_segment_failure_is_separate_and_redacted(self):
        failure = OSError("private response " + BASE)
        failure.status = "HTTP_403"
        fetch = Mock(side_effect=[MEDIA, failure])
        result = media.check(BASE, fetch, decode=True)
        self.assertEqual(result["manifest"]["status"], "OK")
        self.assertEqual(result["play"]["status"], "HTTP_403")
        self.assertNotIn(BASE, json.dumps(result))
        failure.status = "bad " + BASE
        result = media.check(BASE, Mock(side_effect=failure), decode=True)
        self.assertEqual(result["manifest"]["status"], "FETCH_FAILED")

    def test_bounds_and_scrambled_inputs(self):
        with patch.object(media, "_tool") as tool:
            scrambled = b"\x47\x40\x00\x90" + bytes(184)
            self.assertEqual(media.decode_bytes(scrambled * 3)["status"], "ENCRYPTED")
            self.assertEqual(media.decode_bytes(bytes(4) + b"ftyp" + b"xxxxencv")["status"], "ENCRYPTED")
            self.assertEqual(media.decode_bytes(b"#EXTM3U")["status"], "UNSUPPORTED_MEDIA")
            fetch = Mock(return_value=bytes(media.PLAYLIST + 1))
            self.assertEqual(media.check(BASE, fetch)["manifest"]["status"], "SIZE_LIMIT")
            tool.assert_not_called()


@unittest.skipUnless(
    all(shutil.which(x) for x in ("ffmpeg", "ffprobe", "bwrap", "prlimit")),
    "Needs FFmpeg 7+, bubblewrap and prlimit",
)
class DecodeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.files = fixtures()

    def setUp(self):
        self.seen = []

    def fetch(self, url, limit):
        self.seen.append(url)
        data = self.files[url]
        self.assertLessEqual(len(data), limit)
        return data

    def test_real_mp4_no_suffix_and_seekable_local_bytes(self):
        data = self.files[BASE + "clip"]
        result = media.decode_bytes(data, 1)
        self.assertEqual((result["status"], result["frames"]), ("OK", 12))
        direct = media.check(BASE + "clip", self.fetch, 2, True)
        self.assertEqual(direct["manifest"]["status"], "DIRECT")
        self.assertEqual(direct["play"]["frames"], 24)
        self.assertEqual(direct["play"]["fps"], 12)
        self.assertGreater(direct["play"]["decodeFps"], 0)
        self.assertNotIn(BASE, json.dumps(direct))

    def test_real_hls_video_sample(self):
        result = media.check(BASE + "master", self.fetch, seconds=2, decode=True)
        self.assertEqual(result["manifest"]["count"], 4)
        played = result["play"]
        self.assertEqual(played["status"], "OK")
        self.assertTrue(played["ptsAdvanced"])
        self.assertEqual((played["frames"], played["distinctFrames"]), (24, 24))
        self.assertEqual((played["width"], played["height"]), (160, 90))
        self.assertEqual(
            self.seen,
            [BASE + "master", BASE + "low/index", BASE + "low/index0.ts", BASE + "low/index1.ts"],
        )

    def test_independent_segment_positions_and_discontinuity(self):
        first = self.files[BASE + "low/index0.ts"]
        playlist = MEDIA.replace(b"part.ts", b"part.jpeg") + b"#EXT-X-DISCONTINUITY\n"
        playlist += b"#EXTINF:1,\nsecond.ts\n#EXTINF:1,\nthird.ts\n#EXTINF:1,\npart.jpeg\n"
        prefix = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + bytes(16) + b"\xff\xd9"
        targets = {BASE + "list": playlist, BASE + "part.jpeg": prefix + first, BASE + "third.ts": first}
        fetch = Mock(side_effect=lambda url, limit: targets[url])
        result = media.points(BASE + "list", fetch)
        self.assertEqual([r["index"] for r in result["points"]], [0, 2, 3])
        self.assertEqual([r["status"] for r in result["points"]], ["OK", "OK", "SHARED_SEGMENT"])
        self.assertEqual(result["points"][0]["preambleBytes"], len(prefix))
        self.assertEqual(result["points"][0]["frames"], 12)
        self.assertEqual(fetch.call_count, 3)
        self.assertNotIn(BASE, json.dumps(result))
        info, video = media.preview(BASE + "list", fetch, 1, segment=2)
        self.assertEqual((info["index"], info["segments"]), (2, 1))
        self.assertEqual(media._kind(video), "MP4")
        with self.assertRaisesRegex(media._Stop, "INVALID_SEGMENT"):
            media.preview(BASE + "list", fetch, segment=4)
        # Existing routine cannot join two discontinuous timelines.
        self.assertEqual(media.check(BASE + "list", fetch)["manifest"]["status"], "UNSUPPORTED_HLS")

    def test_segments_capped(self):
        result = media.check(BASE + "low/index", self.fetch, 5, True)
        self.assertEqual(result["play"]["segments"], 3)
        self.assertEqual(result["play"]["frames"], 36)
        self.assertNotIn(BASE + "low/index3.ts", self.seen)

    def test_only_first_segment_without_independence_tag(self):
        playlist = self.files[BASE + "low/index"].replace(b"#EXT-X-INDEPENDENT-SEGMENTS", b"")
        result = media.check(
            BASE + "low/index", Mock(side_effect=[playlist, self.files[BASE + "low/index0.ts"]]), 5, True
        )
        self.assertEqual(result["play"]["frames"], 12)
        self.assertEqual(result["play"]["segments"], 1)
