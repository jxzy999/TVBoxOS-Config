"""Offline public homepage checks. No real sites or recordings."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from audit_tools import public_listing as probe

BASE = "https://example.org/"
PAGE = b"""<a href="/v/11.html" title="Alpha"></a>
<a href="/v/12.html"><img alt="Bravo"></a>
<a href="https://example.org/v/13.html">Charlie</a>"""


class PublicListingTest(unittest.TestCase):
    def test_unique_titles_on_one_route(self):
        page = PAGE + b'<a href="/v/31.html">Alpha</a>' + PAGE
        self.assertEqual(probe.listing(BASE, page), ("LISTING", 3))
        mixed = PAGE.replace(b"/v/11.html", b"/play/11")
        self.assertEqual(probe.listing(BASE, mixed), ("NO_LISTING", 0))

    def test_excludes_navigation_untrusted_anchors_and_media(self):
        for path in (
            b"//other.test/v/",
            b"/login/",
            b"/v/1?key=",
            b"/v/2#",
            b"/video/",
        ):
            page = b"".join(
                b'<a href="' + path + str(i).encode() + b'">Sample %d</a>' % i
                for i in range(5)
            )
            self.assertEqual(probe.listing(BASE, page), ("NO_LISTING", 0))
        self.assertEqual(
            probe.listing(BASE, PAGE.replace(b".html", b".m3u8")), ("NO_LISTING", 0)
        )
        self.assertEqual(
            probe.listing(BASE, b"<script>" + PAGE + b"</script>"), ("NO_LISTING", 0)
        )
        self.assertEqual(
            probe.listing(BASE, b"<template>" + PAGE + b"</template>"),
            ("NO_LISTING", 0),
        )
        for marker in (
            b"<base href='/'>",
            b"captcha",
            b"<input type=password>",
            b"window.location",
        ):
            self.assertEqual(probe.listing(BASE, PAGE + marker), ("RESTRICTED", 0))

    def test_private_destination_is_skipped(self):
        with (
            patch.object(
                probe.socket,
                "getaddrinfo",
                return_value=[(0, 0, 0, 0, ("127.0.0.1", 0))],
            ),
            patch.object(probe, "_request") as request,
        ):
            self.assertEqual(probe.fetch(BASE), ("DNS_RESTRICTED", b""))
            request.assert_not_called()

    def test_policy_and_redirects(self):
        with (
            patch.object(
                probe.socket, "getaddrinfo", return_value=[(0, 0, 0, 0, ("1.1.1.1", 0))]
            ),
            patch.object(probe.time, "sleep") as wait,
            patch.object(probe, "_request") as request,
        ):
            for code, data, status in (
                (200, b"User-agent: *\nDisallow: /", "ROBOTS_DENIED"),
                (200, b"<html>blocked", "ROBOTS_UNREADABLE"),
                (409, b"", "ROBOTS_HTTP_409"),
                (302, b"", "ROBOTS_HTTP_302"),
            ):
                request.reset_mock()
                request.return_value = (code, {}, data)
                self.assertEqual(probe.fetch(BASE), (status, b""))
                self.assertEqual(
                    [c.args[0] for c in request.call_args_list], [BASE + "robots.txt"]
                )
            request.reset_mock()
            request.side_effect = [
                (200, {}, b"User-agent: *\nCrawl-delay: 5"),
                (302, {"Location": "/redirect"}, b""),
            ]
            self.assertEqual(probe.fetch(BASE), ("HTTP_302", b""))
            wait.assert_called_once_with(5)
            self.assertEqual(request.call_count, 2)

    def test_fails_closed_when_plan_or_snapshot_changes(self):
        sid = "L12-S057"
        plan = [(sid, "BASE", BASE)]
        checks = [
            {
                "target": probe.sha(BASE.encode()),
                "status": "RESPONSE",
                "http": 200,
                "prefix": "HTML",
            }
        ]
        digest = probe.sha(json.dumps(plan, separators=(",", ":")).encode())
        with (
            TemporaryDirectory() as tmp,
            patch.object(
                probe, "collect", return_value=({sid: {"hash": "original"}}, plan)
            ),
        ):
            work = Path(tmp)
            evidence = work / "source.jsonl"
            row = {
                "id": sid,
                "hash": "original",
                "status": "RESPONSE",
                "checks": checks,
            }
            evidence.write_text(json.dumps(row))
            with self.assertRaises(ValueError):
                probe.targets(work, evidence)
            with patch.object(probe, "REVIEWED", {digest}):
                self.assertEqual(
                    probe.targets(work, evidence), {sid: ("original", BASE)}
                )
                evidence.write_text(json.dumps({**row, "hash": "changed"}))
                with self.assertRaises(ValueError):
                    probe.targets(work, evidence)

    def test_offline_and_shared_homepage(self):
        selected = {"A": ("hashA", BASE), "B": ("hashB", BASE)}
        load = Mock(return_value=("OK", PAGE, "2026-01-01T00:00:00+00:00"))
        with (
            TemporaryDirectory() as tmp,
            patch.object(probe, "targets", return_value=selected),
        ):
            out = Path(tmp) / "out"
            probe.run(None, None, out, load=load)
            load.assert_not_called()
            self.assertFalse(out.exists())
            probe.run(None, None, out, online=True, load=load)
            load.assert_called_once_with(BASE)
            text = (out / "rows.jsonl").read_text()
            self.assertNotIn("Alpha", text)
            self.assertNotIn("example.org", text)
            self.assertEqual([json.loads(s)["rows"] for s in text.splitlines()], [3, 3])
