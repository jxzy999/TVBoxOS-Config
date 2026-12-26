"""Offline checks for public template conversion and one-episode inspection."""

import json
import unittest

from unix_tvbox.http import Failure
from unix_tvbox.sources import Source
from unix_tvbox.web_rules import compile_rule, probe

ROOT = "https://reviewed.example.org/"
FIELDS = {"分类url": ROOT + "list/{cateId}/{catePg}", "分类": "电影$1", "请求头": "User-Agent$IGNORE"}
HOME = b'<a class="hl-item-thumb" title="Demo" href="/voddetail/2.html"></a>'
DETAIL = b"""<h1>Demo</h1>
<a href="/vodplay/20-1-1.html">Other</a>
<a href="//other.example.org/vodplay/2-1-1.html">Third party</a>
<a href="/vodplay/2-1-2.html">One</a>
<a href="/vodplay/2-1-2.html">Duplicate</a>"""


class Offline:
    def __init__(self, episode, category=None):
        self.calls = []
        self.pages = {
            ROOT: HOME,
            ROOT + "list/1/1": category or Failure("HTTP_404"),
            ROOT + "voddetail/2.html": DETAIL,
            ROOT + "vodplay/2-1-2.html": episode,
        }

    def scoped(self, origins, *, web):
        if origins != {ROOT.rstrip("/")} or not web:
            raise AssertionError("Expected a single origin with robots checks enabled")

        def fetch(url):
            self.calls.append(url)
            result = self.pages[url]
            if isinstance(result, Exception):
                raise result
            return result

        return fetch


class PlanTests(unittest.TestCase):
    source = Source("L01-S001", "sites", {"api": "csp_HBPQCAT", "ext": "./external.json"}, "digest")

    def test_external_fields_and_restricted_templates(self):
        self.assertIsNone(compile_rule(self.source))
        self.assertIsNone(compile_rule(self.source, {**FIELDS, "请求头": "Cookie$private"}))
        plan = compile_rule(self.source, FIELDS)
        self.assertNotIn("IGNORE", json.dumps(plan))
        plan["endpoint"] = "https://another.example.org/"
        with self.assertRaises(ValueError):
            probe(plan, Offline(b""))

    def test_static_html_and_cross_origin_rejection(self):
        plan = compile_rule(self.source, FIELDS)
        for page, status in (
            (b'<iframe src="https://other.example.org/play"></iframe>', "IFRAME"),
            (b'<script>var player_aaaa={"encrypt":1}</script>', "OPAQUE_PLAYER"),
            (b'<video src="//other.example.org/1.mp4"></video>', "NEEDS_PARSE"),
            (b'<video src="/file/1.mp4"></video>', "OK"),
        ):
            with self.subTest(status=status):
                client = Offline(page)
                stages, urls = probe(plan, client, "")
                self.assertEqual(stages["home"]["count"], 1)
                self.assertEqual(stages["detail"]["episodes"], 1)
                self.assertEqual(stages["resolve"]["status"], status)
                self.assertEqual(urls, [ROOT + "file/1.mp4"] if status == "OK" else [])
                self.assertEqual(client.calls, list(client.pages))

    def test_http_denial_stops_detail_and_episode(self):
        client = Offline(b"", Failure("HTTP_403"))
        stages, urls = probe(compile_rule(self.source, FIELDS), client, "")
        self.assertEqual(stages["detail"]["status"], "SKIPPED")
        self.assertEqual(len(client.calls), 2)
        self.assertFalse(urls)


if __name__ == "__main__":
    unittest.main()
