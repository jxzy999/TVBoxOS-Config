"""Offline checks for the Unix FFmpeg probe. No sample downloads or account data."""

import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from audit_tools import unix_decode as decoder


def hashes(*frames):
    return "#tb 0: 1/30000\n" + "".join(
        f"0, {pts}, {pts}, 1000, 14400, {token * 64}\n" for pts, token in frames
    )


STREAM = json.dumps(
    {
        "streams": [
            {
                "codec_name": "hevc",
                "profile": "Main 10",
                "width": 3840,
                "height": 2160,
                "pix_fmt": "yuv420p10le",
                "avg_frame_rate": "30/1",
                "nb_frames": "2",
                "color_transfer": "smpte2084",
                "color_primaries": "bt2020",
                "duration": "0.066667",
            }
        ]
    }
)


class DecodeTests(TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.path = Path(work.name) / "x3_hdr4k.mp4"
        self.path.write_bytes(b"\x00\x00\x00\x18ftypisom")

    def test_no_remote_and_no_fake_playlist(self):
        with patch.object(decoder, "run_cmd") as run:
            linked = self.path.with_name("symlink.mp4")
            linked.symlink_to(self.path)
            for path in [linked, Path("https://example.org/movie.mp4"), Path("file.m3u8")]:
                self.assertEqual(decoder.decode(path)["status"], "NOT_LOCAL_MP4")
            self.path.write_bytes(b"#EXTM3U\nhttps://example.org/stream")
            self.assertEqual(decoder.decode(self.path)["status"], "NOT_MP4")
            run.assert_not_called()

    def test_hdr_and_local_only_flags(self):
        with patch.object(decoder, "run_cmd", side_effect=[STREAM, hashes((0, "a"), (1000, "b"))]) as run:
            result = decoder.decode(self.path)
        self.assertEqual((result["status"], result["hdr"], result["fps"]), ("OK", "PQ", 30.0))
        self.assertEqual((result["frames"], result["lastPtsUs"]), (2, 33333))
        self.assertEqual(run.call_count, 2)
        for call in run.call_args_list:
            args, timeout = call.args
            self.assertEqual(args[args.index("-protocol_whitelist") + 1], "file")
            self.assertEqual(args[args.index("-enable_drefs") + 1], "0")
            self.assertEqual(args[args.index("-f") + 1], "mov")
            self.assertGreater(timeout, 0)
        self.assertNotIn(str(self.path.parent), json.dumps(result))

    def test_zero_frames_audio_only_and_short_decode(self):
        for output, status in [
            (['{"streams": []}'], "NO_VIDEO"),
            ([STREAM, ""], "NO_FRAMES"),
            ([STREAM, hashes((0, "a"))], "FRAME_COUNT_MISMATCH"),
            ([STREAM, hashes((1000, "a"), (0, "b"))], "TIMESTAMPS_NOT_ADVANCING"),
            ([STREAM, hashes((0, "a"), (1000, "a"))], "NO_VISUAL_CHANGE"),
        ]:
            with patch.object(decoder, "run_cmd", side_effect=output):
                self.assertEqual(decoder.decode(self.path)["status"], status)

    def test_probe_decode_timeout_or_error(self):
        expired = subprocess.TimeoutExpired(["private"], 1)
        failed = subprocess.CalledProcessError(1, ["private"])
        for reply, status in [
            ([expired], "PROBE_TIMEOUT"),
            ([failed], "PROBE_FAILED"),
            ([STREAM, expired], "DECODE_TIMEOUT"),
            ([STREAM, failed], "DECODE_FAILED"),
        ]:
            with patch.object(decoder, "run_cmd", side_effect=reply):
                result = decoder.decode(self.path)
                self.assertEqual(result["status"], status)
                self.assertNotIn("private", json.dumps(result))
