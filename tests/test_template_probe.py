"""Synthetic static rule tests, no network, titles or files from the live run."""

import json
import unittest
from unittest.mock import patch

from audit_tools import template_probe as probe

BASE = "https://example.org/list/1.html"
PQ = {
    "数组": '<div class="card">&&</div>',
    "标题": 'title="&&"',
    "链接": 'href="&&"',
    "播放数组": "<ul>&&</ul>",
    "播放列表": "<li>&&</li>",
}
LIST = b'<div class="card"><a href="/archives/43/" title="Example"></a></div>'


class Immediate:
    def call(self, func, *args):
        return func(*args), 1


class Templates(unittest.TestCase):
    def run_case(self, detail):
        calls = []

        def get(url):
            calls.append(url)
            return "OK", LIST if url == BASE else detail

        r = probe.simulate(("L01-S001", "a", "csp_XBPQ", PQ, BASE), get, Immediate())
        self.assertEqual(calls, [BASE, "https://example.org/archives/43/"])
        return r

    def test_episode_reference_only(self):
        r = self.run_case(
            b'<title>Example</title><ul><li><a href="/watch/1">One</a></li>'
            b'<li><a href="/two.mp4">Two</a></li><li><a href="https://other.example.org/m.m3u8">Skip</a></li>'
            b'<li><a href="/watch/1">Duplicate</a></li></ul>'
        )
        self.assertEqual(
            (r["rows"], r["detailRows"], r["episodes"], r["direct"]), (1, 1, 2, 1)
        )
        self.assertNotIn("://", json.dumps(r))
        self.assertNotIn("Example", json.dumps(r))

    def test_mismatch_and_challenge(self):
        self.assertEqual(
            self.run_case(b"<title>Unknown</title>")["status"], "DETAIL_MISMATCH"
        )
        self.assertEqual(
            self.run_case(b"<script>location.href='/go'</script>")["status"],
            "DETAIL_REDIRECT_SCRIPT",
        )
        self.assertEqual(
            self.run_case(b"<input type=password>")["status"], "DETAIL_CHALLENGE"
        )

    def test_public_detail_only(self):
        for v in (
            "https://other.example.org/v/10.html",
            "/v/1.html?token=value",
            "/download/42",
            "/film.mp4",
            "/login",
            "javascript:void(0)",
            "/v/../login",
        ):
            self.assertIsNone(probe.safe_link(BASE, v, True))

    def test_category(self):
        rule = {
            "分类": "A$4#B$5",
            "分类url": "https://example.org/{cateId}/{catePg}.html",
        }
        self.assertEqual(
            probe.category("L01-S001", rule), "https://example.org/4/1.html"
        )
        rule["分类url"] = "https://example.org/{unknown}/"
        with self.assertRaises(ValueError):
            probe.category("L01-S001", rule)

    def test_jsonp(self):
        rule = {
            "分类列表数组规则": "data.items",
            "分类Json数据二次截取": "jsonp(&&);",
            "分类片单链接": "id",
            "分类片单标题": "name",
            "分类片单链接加前缀": "https://example.org/play/",
        }
        text = 'jsonp({"data":{"items":[{"name":"Demo","id":"12"},{"name":"Bad","id":"x"}]}});'
        self.assertEqual(
            probe.listing("csp_XYQHiker", rule, text, BASE),
            {"https://example.org/play/12": "Demo"},
        )

    def test_no_redirect(self):
        with (
            patch.object(
                probe.socket, "getaddrinfo", return_value=[(0, 0, 0, 0, ("1.1.1.1", 0))]
            ),
            patch.object(probe, "_request", return_value=(302, {}, b"")) as request,
        ):
            self.assertEqual(probe.fetch(BASE), ("HTTP_302", b""))
            request.assert_called_once()

    def test_combine_retains_current_failure(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as tmp:
            old, new, out = (Path(tmp) / name for name in ("old", "new", "summary"))
            previous = self.run_case(
                b'<title>Example</title><ul><li><a href="/watch/1">One</a></li></ul>'
            )
            latest = {
                **previous,
                "status": "CATEGORY_HTTP_503",
                "rows": 0,
                "detailRows": 0,
                "episodes": 0,
            }
            old.write_text(json.dumps(previous))
            new.write_text(json.dumps(latest))
            probe.combine(old, new, out)
            merged = json.loads(out.read_text())
            self.assertEqual(merged["selected"], "previous")
            self.assertEqual(merged["currentStatus"], "CATEGORY_HTTP_503")
            self.assertEqual(merged["episodes"], 1)
            new.write_text(json.dumps({**latest, "hash": "changed"}))
            with self.assertRaises(ValueError):
                probe.combine(old, new, out)
