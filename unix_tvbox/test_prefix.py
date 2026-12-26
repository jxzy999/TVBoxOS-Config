"""The MP4 prefix is a bounded observation, never a complete media cache."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from . import http, pending, request, watch
from .test_media import BASE, fixtures

LINK = BASE + "public.mp4"
SCOPE = {BASE[:-1]}
MP4 = b"\x00\x00\x00\x18ftypisom\x00\x00\x00\x00mp42"


class PrefixTest(unittest.TestCase):
    def test_strict_partial_or_complete(self):
        for code, span, ok in (
            (206, "bytes 0-3/55", True),
            (206, "bytes 0-3/4", True),
            (206, "bytes 1-4/5", False),
            (206, "bytes 0-4/5", False),
            (206, "bytes 0-3/3", False),
            (206, "bytes 0-3/*", False),
            (206, None, False),
            (200, None, True),
            (200, "bytes 0-3/4", False),
        ):
            with self.subTest(code=code, span=span):
                call = Mock(return_value=(code, {"Content-Range": span}, b"data"))
                if ok:
                    self.assertEqual(request.read_prefix(call, LINK, 5, 4), (code, None, b"data"))
                else:
                    with self.assertRaisesRegex(http.Failure, "INVALID_RANGE"):
                        request.read_prefix(call, LINK, 5, 4)
                call.assert_called_once_with(LINK, 5, 5, headers={"Range": "bytes=0-3"}, probe=True)

    def test_size_limit_and_mismatched_responses(self):
        for header, data, expected in [
            ({}, b"12345", "SIZE_LIMIT"),
            ({"Content-Length": "10"}, b"1234", "INVALID_RANGE"),
            ({}, b"", "INVALID_RANGE"),
        ]:
            with self.assertRaisesRegex(http.Failure, expected):
                request.read_prefix(Mock(return_value=(200, header, data)), LINK, 5, 4)
        for code in [302, 403, 416, 503]:
            self.assertEqual(
                request.read_prefix(Mock(return_value=(code, {}, b"bad")), LINK, 5, 4), (code, None, b"")
            )

    def test_scope_range_size_cache_and_privacy(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            call = Mock(return_value=(206, {"Content-Range": f"bytes 0-{len(MP4) - 1}/4567"}, MP4))
            c = http.Client(p, online=True, transport=call, dns=Mock())
            for link in [
                LINK.replace("https:", "http:"),
                LINK + "?p=a",
                BASE + "cat.m3u8",
                BASE + "login/a.mp4",
                LINK.replace("org", "net"),
            ]:
                with self.assertRaisesRegex(http.Failure, "RESTRICTED"):
                    c.mp4_prefix(link, SCOPE, len(MP4))
            for size in [0, True, 16 * 1024 * 1024 + 1]:
                with self.assertRaisesRegex(http.Failure, "SIZE_LIMIT"):
                    c.mp4_prefix(LINK, SCOPE, size)
            call.assert_not_called()
            for _ in range(2):
                self.assertEqual(c.mp4_prefix(LINK, SCOPE, len(MP4)), MP4)
            call.assert_called_once()
            meta = next(p.glob("*.json")).read_text()
            self.assertNotIn(BASE, meta)
            self.assertEqual(json.loads(meta)["httpStatus"], 206)
            (p / "other").mkdir()
            offline = pending.Offline([p / "other", p])
            self.assertEqual(offline.mp4_prefix(LINK, SCOPE, len(MP4)), MP4)
            with self.assertRaisesRegex(http.Failure, "OFFLINE_MISS"):
                offline.get(LINK, limit=len(MP4))
            with self.assertRaisesRegex(http.Failure, "OFFLINE_MISS"):
                offline.mp4_prefix(LINK, SCOPE, len(MP4) + 1)
            next(p.glob("*.bin")).write_bytes(b"x" * len(MP4))
            with self.assertRaisesRegex(http.Failure, "CACHE_CHANGED"):
                offline.mp4_prefix(LINK, SCOPE, len(MP4))

    def test_prefix_display_only_when_selected(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = fixtures()[BASE + "clip"]
            call = Mock(return_value=(206, {"Content-Range": f"bytes 0-{len(data) - 1}/{len(data)}"}, data))
            c = http.Client(Path(tmp), online=True, transport=call, dns=Mock())
            with patch.object(watch.browser_video, "render", return_value={"status": "TEST_RENDERER"}):
                obs = watch.display(LINK, c, seconds=2, approved=SCOPE, mp4_range=True)
                self.assertEqual(obs["manifest"]["sample"], "MP4_PREFIX")
                self.assertEqual(obs["manifest"]["bytes"], len(data))
                self.assertEqual(call.call_args.kwargs["headers"]["Range"], "bytes=0-2097151")
                with self.assertRaisesRegex(http.Failure, "MEDIA_ORIGIN_REQUIRED"):
                    watch.display(LINK, c, seconds=2, mp4_range=True)

    def test_prefix_subprocess_keeps_binary_and_timeout(self):
        with patch.object(
            request.subprocess, "run", return_value=Mock(stdout=b"206\n" + MP4, returncode=0)
        ) as sub:
            self.assertEqual(request.bounded(LINK, 5, len(MP4), prefix=True), (206, None, MP4))
            self.assertTrue(json.loads(sub.call_args.kwargs["input"])[-1])
            self.assertEqual(sub.call_args.kwargs["timeout"], 7)
        with patch.object(
            request.subprocess, "run", return_value=Mock(stdout=b"INVALID_RANGE\n", returncode=0)
        ):
            with self.assertRaisesRegex(http.Failure, "INVALID_RANGE"):
                request.bounded(LINK, 5, 4, prefix=True)
