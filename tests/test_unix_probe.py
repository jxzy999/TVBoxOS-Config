"""Deterministic Unix metadata probes using in-memory fixtures. No real requests."""

import io
import json
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from audit_tools import unix_probe as unix


def directory(identifier="7", address=None, title="自然"):
    row = {"vod_id": identifier, "vod_name": title, "type_name": "纪录片"}
    if address:
        row["vod_play_url"] = "正片$" + address
    return json.dumps({"list": [row]}, ensure_ascii=False).encode()


class UnixProbeTests(TestCase):
    def setUp(self):
        # Disable the real delay except in the explicit clock test.
        gap = patch.object(unix, "GAP", 0)
        self.addCleanup(gap.stop)
        gap.start()

    def test_only_matching_public_metadata_and_no_media_request(self):
        listing = directory()
        detail = directory(address="https://example.org/media.m3u8")
        with patch.object(
            unix.catalog, "_request", side_effect=[(200, {}, listing), (200, {}, detail)]
        ) as get:
            event = unix.probe(("L01-S001", 1, "https://example.org/api"), 1, unix.Pace())
        self.assertEqual(
            [s.args[0] for s in get.call_args_list],
            [
                "https://example.org/api",
                "https://example.org/api?ac=detail&ids=7",
            ],
        )
        self.assertTrue(event["success"] and event["direct"])
        self.assertEqual(
            event["fingerprint"],
            unix.catalog.digest((unix.catalog.digest(listing) + unix.catalog.digest(detail)).encode()),
        )
        self.assertNotIn("example.org", json.dumps(event))

    def test_valid_indirect_detail_and_failure_reasons(self):
        for raw, ok, expected in [
            (directory(address="https://example.org/watch/7"), True, "OK"),
            (directory(identifier="8", address="https://example.org/8.mp4"), False, "DETAIL_MISMATCH"),
            (directory(address="https://example.org/7.mp4?token=abc"), False, "DETAIL_NO_PUBLIC_URL"),
        ]:
            replies = [(200, {}, directory()), (200, {}, raw)]
            with patch.object(unix.catalog, "_request", side_effect=replies):
                event = unix.probe(("L01-S001", 1, "https://example.org/api"), 1, unix.Pace())
            self.assertEqual((event["success"], event["direct"], event["status"]), (ok, False, expected))

    def test_unsafe_id_and_no_music_details(self):
        for raw in (directory("a?type=x"), directory(title="音乐会")):
            with patch.object(unix.catalog, "_request", return_value=(200, {}, raw)) as get:
                event = unix.probe(("L01-S001", 1, "https://example.org/api"), 1, unix.Pace())
            self.assertEqual(get.call_count, 1)
            self.assertEqual(event["status"], "NO_MATCHING_SAMPLE")

    def test_playlist_private_and_timeout_are_redacted(self):
        for raw, status in [
            (b"A,http://127.0.0.1/stream", "NO_PUBLIC_CHANNEL"),
            (b"A,https://example.org/live.m3u8", "OK"),
            (TimeoutError("private details https://example.org/"), "REQUEST_FAILED"),
        ]:
            reply = raw if isinstance(raw, Exception) else (200, {}, raw)
            with patch.object(unix, "_request", side_effect=[reply]) as get:
                event = unix.probe(("L01-L001", "live", "https://example.org/list"), 1, unix.Pace())
            self.assertEqual(get.call_count, 1)
            self.assertEqual(event["status"], status)
            self.assertNotIn("example.org", json.dumps(event))

    def test_round_median_excludes_failures_and_rejects_missing_evidence(self):
        rows = [
            {
                "id": "x",
                "success": True,
                "direct": True,
                "fingerprint": "f",
                "round": i,
                "elapsedMs": i * 10,
                "rows": 12,
            }
            for i in range(1, 4)
        ]
        rows[1].update(success=False, status="HTTP_503", elapsedMs=999)
        result = unix.summarize(rows)["results"][0]
        self.assertEqual((result["success"], result["medianMs"], result["failures"]), (2, 20, ["HTTP_503"]))
        with self.assertRaises(ValueError):
            unix.summarize(rows[:2])
        with self.assertRaises(ValueError):
            unix.summarize([rows[0], rows[1], rows[1]])

    def test_clock_per_host_gap_is_not_latency(self):
        with (
            patch.object(unix, "GAP", 1),
            patch.object(unix.time, "sleep") as sleep,
            patch.object(unix.time, "monotonic", side_effect=[0.0, 0.0, 0.15, 0.25, 1.0, 1.2]),
        ):
            pace = unix.Pace()
            self.assertEqual(pace.call(int, 1), (1, 150))
            self.assertEqual(pace.call(int, 2), (2, 200))
            sleep.assert_called_once_with(0.75)

    def test_reviewed_only_and_private_outputs(self):
        url = "https://example.org/list"
        with (
            TemporaryDirectory() as tmp,
            patch.object(
                unix.live,
                "APPROVED",
                {
                    "L01-L001": unix.catalog.digest(url.encode()),
                },
            ),
            patch.object(unix.catalog, "APPROVED", {"L01-S001": None}),
        ):
            work = Path(tmp)
            source = work / "upstream"
            source.mkdir()
            (source / "duo.json").write_text(json.dumps({"urls": [{"url": "https://example.org/"}]}))
            path = source / "01.json"
            path.write_text(json.dumps({"lives": [{"url": url}]}))
            with patch.object(unix, "drive_class", return_value=True):
                self.assertEqual(list(unix.targets(work)), [])
            with patch.object(unix, "drive_class", return_value=False):
                with (
                    patch.object(unix, "_request", return_value=(302, {}, b"")) as get,
                    redirect_stdout(io.StringIO()),
                ):
                    unix.run(work)
                self.assertEqual(get.call_count, 3)
                out = work / "unix-probe"
                summary = json.loads((out / "summary.json").read_text())
                self.assertEqual(summary["results"][0]["success"], 0)
                self.assertEqual(summary["results"][0]["failures"], ["HTTP_302"])
                self.assertNotIn("example.org", (out / "attempts.jsonl").read_text())
                path.write_text(json.dumps({"lives": [{"url": url + "/changed"}]}))
                with self.assertRaises(ValueError):
                    list(unix.targets(work))
