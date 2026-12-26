"""Synthetic responses only. No JS runtime, DNS or network required."""

import json
import os
import unittest
from pathlib import Path
from urllib.parse import quote_plus

from unix_tvbox import parsers

SAMPLE = "https://owned.example.org/qa/demo~v1.mp4"
PAGE = "https://watch.example.org/clip/42"
MEDIA = "https://cache.example.org/demo.mp4"
BASE = "https://parser.example.org/play?url="


class ParserTests(unittest.TestCase):
    def check(self, kind, response=None, sample=SAMPLE, url=BASE, **settings):
        item = dict(name="测试", type=kind, url=url, **settings)
        calls = []

        def fetch(value):
            calls.append(value)
            if isinstance(response, Exception):
                raise response
            if isinstance(response, str):
                return response.encode()
            return json.dumps(response).encode()

        stages, urls = parsers.probe("L05-P001", item, fetch, sample)
        self.assertEqual(set(stages), {"resolve"})
        stage = stages["resolve"]
        self.assertRegex(stage["status"], r"^[A-Z0-9_]+$")
        self.assertTrue(all(type(value) is int for key, value in stage.items() if key != "status"))
        self.assertEqual(stage["count"], len(urls))
        self.assertEqual(stage["requests"], len(calls))
        if response is None:
            self.assertFalse(calls)
            self.assertEqual(parsers.request_url(item, sample), "")
        else:
            self.assertEqual(calls, [parsers.request_url(item, sample)])
            self.assertEqual(
                calls[0], BASE + (sample if str(kind) == "0" else quote_plus(sample).replace("~", "%7E"))
            )
        return stage["status"], urls, stage["direct"]

    def test_no_sample_no_requests(self):
        self.assertEqual(self.check(0, sample="")[0], "WEBVIEW_TEMPLATE_ONLY")
        self.assertEqual(self.check("1", sample="")[0], "JSON_TEMPLATE_ONLY")
        self.assertEqual(self.check(2)[0], "JSON_EXTENSION_REQUIRED")
        self.assertEqual(self.check(3)[0], "AGGREGATOR_REQUIRED")
        self.assertEqual(self.check(4)[0], "MIXED_PARSER_REQUIRED")
        self.assertEqual(self.check(True)[0], "UNSUPPORTED")

    def test_sensitive_and_ambiguous_fields(self):
        for url in [
            "http://127.0.0.1/test?url=",
            "https://pan.quark.cn/play?url=",
            "https://parser.example.org/play?key=abc&url=",
            BASE + "&url=",
            "https://parser.example.org/play?redirect=",
            "proxy://local",
            "",
        ]:
            self.check(1, url=url)
        self.check(1, ext={"headers": {"Cookie": "test"}})
        self.check(1, ext={"header": {"Authorization": "test"}})
        self.check(1, ext={"flag": ["百度网盘"]})
        self.check(0, header={"user-agent": "test"})
        self.check(0, ext="{}")

    def test_must_opt_in_to_public_sample(self):
        for sample in [
            SAMPLE + "?token=x",
            SAMPLE + "?q=1",
            SAMPLE + "#",
            SAMPLE + "&n=2",
            "http://owned.example.org/clip.mp4",
            "https://local.lan/demo.mp4",
            "https://owned.example.org/../clip.mp4",
            "https://owned.example.org/demo.mp3",
            "https://pan.baidu.com/file.mp4",
            "https://owned.example.org/plugin.js",
        ]:
            self.assertEqual(self.check(1, sample=sample)[0], "RESTRICTED_SAMPLE")

    def test_android_json_detail_and_parse_flag(self):
        self.assertEqual(
            self.check("1", {"data": {"url": MEDIA}}, ext={"header": {"User-Agent": "test"}}),
            ("OK", [MEDIA], 1),
        )
        self.assertEqual(self.check(1, {"url": "video://" + MEDIA}), ("NEEDS_PARSE", [MEDIA], 0))
        self.assertEqual(self.check(1, {"url": MEDIA, "data": {"parse": "1"}}), ("NEEDS_PARSE", [MEDIA], 0))
        self.assertEqual(self.check(1, {"url": PAGE}), ("NEEDS_PARSE", [PAGE], 0))
        self.assertEqual(
            self.check(1, {"data": {"url": "//cache.example.org/demo.mp4"}}),
            ("OK", ["http://cache.example.org/demo.mp4"], 1),
        )

    def test_echoes_are_not_evidence(self):
        self.assertEqual(self.check(1, {"url": SAMPLE}), ("ECHO_ONLY", [], 0))
        self.assertEqual(self.check(0, '<video src="' + SAMPLE + '"></video>'), ("ECHO_ONLY", [], 0))

    def test_restricted_and_invalid_responses(self):
        for data in [
            {"url": MEDIA, "header": {"cookie": "x"}},
            {"url": MEDIA + "?sig=abc"},
            {"url": "http://127.0.0.1/movie.mp4"},
            {"url": "https://pan.quark.cn/file.mp4"},
            {"url": MEDIA, "data": {"token": "x"}},
            {"url": "data:application/octet-stream,abc"},
        ]:
            self.assertEqual(self.check(1, data), ("RESTRICTED_RESPONSE", [], 0))
        self.assertEqual(self.check(1, "<html>")[0], "INVALID_DATA")
        self.assertEqual(self.check(1, {})[0], "NO_URL")
        self.assertEqual(self.check(1, "a" * (2 * 1024 * 1024 + 1))[0], "INVALID_DATA")
        self.assertEqual(self.check(1, RuntimeError("private"))[0], "FETCH_FAILED")

    def test_webview_only_static_tags(self):
        html = (
            '<script>let foo = "<video src=bad.mp4>"</script><audio><source src="bad.mp4"></audio>'
            '<picture><source src="not-video.mp4"></picture><video src="/ok.mp4">'
            '<source src="/ok.mp4"><source src="' + MEDIA + '"></video>'
        )
        self.assertEqual(
            self.check(0, html), ("STATIC_MEDIA", ["https://parser.example.org/ok.mp4", MEDIA], 2)
        )
        self.assertEqual(self.check(0, '<script src="/x.js"></script>')[0], "WEBVIEW_REQUIRED")
        self.assertEqual(self.check(0, '<iframe src="/another"></iframe>')[0], "WEBVIEW_REQUIRED")
        self.assertEqual(
            self.check(0, '<video src="http://127.0.0.1/bad.mp4"></video>')[0], "NO_PUBLIC_MEDIA"
        )
        self.assertEqual(self.check(0, '<meta http-equiv="refresh">' + html)[0], "REDIRECT_OR_BASE")

    @unittest.skipUnless(os.getenv("X3_JS_SNAPSHOT"), "private reviewed snapshot not supplied")
    def test_offline_parser_inventory(self):
        from audit_tools.stage import inventory

        rows = [
            parsers.probe(sid, item, self.fail)
            for sid, section, item, _, _ in inventory(Path(os.environ["X3_JS_SNAPSHOT"]))
            if section == "parses"
        ]
        self.assertEqual(len(rows), 91)
        for stages, urls in rows:
            self.assertFalse(urls)
            self.assertEqual(stages["resolve"]["requests"], 0)
            self.assertNotEqual(stages["resolve"]["status"], "OK")


if __name__ == "__main__":
    unittest.main()
