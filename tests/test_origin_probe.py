"""Offline origin checks using synthetic source documents and mocked network I/O."""

import json
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from audit_tools import origin_probe as probe


def site(ext, name="目录"):
    return {"name": name, "key": "demo", "api": "csp_Demo", "type": 3, "ext": ext}


class OriginProbe(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.work = self.root / "work"
        upstream = self.work / "upstream"
        upstream.mkdir(parents=True)
        (self.work / "packages.json").write_text("[]")
        (upstream / "duo.json").write_text(
            json.dumps({"urls": [{"url": "https://example.org/index"}]})
        )
        self.source = upstream / "01.json"
        # A missing mock should never contact the network.
        self.dns = self.enterContext(
            patch.object(probe.socket, "getaddrinfo", side_effect=AssertionError)
        )
        self.get = self.enterContext(
            patch.object(probe, "_request", side_effect=AssertionError)
        )

    def write_sites(self, *items):
        self.source.write_text(json.dumps({"sites": items}))

    def mock_http(self, status, body):
        self.dns.side_effect = None
        self.dns.return_value = [(None, None, None, None, ("1.1.1.1", 0))]
        self.get.side_effect = None
        self.get.return_value = status, {}, body

    def test_filter_and_classify(self):
        self.write_sites(
            site("https://example.org/", "体育直播"),
            site("https://example.org/", "夸克网盘"),
            site({"site": "https://example.org/", "token": "ignored"}),
            site("http://127.0.0.1/"),
            site("https://example.org/api.php/provide/vod/"),
            site("./rules.json"),
            site(
                {
                    "分类url": "https://example.org/v/{cateId}-{catePg}.html",
                    "分类": "动画$12",
                }
            ),
            {**site(""), "type": 1},
        )
        rows, jobs = probe.collect(self.work)
        self.assertEqual(len(rows), 6)
        self.assertNotIn("L01-S002", rows)
        self.assertIn("OTHER_CONTENT", rows["L01-S001"]["tags"])
        self.assertIn("RESTRICTED", rows["L01-S003"]["tags"])
        self.assertIn("CMS_HANDOFF", rows["L01-S005"]["tags"])
        self.assertIn("CONFIG_REFERENCE", rows["L01-S006"]["tags"])
        self.assertEqual(
            jobs,
            [
                ("L01-S001", "BASE", "https://example.org/"),
                ("L01-S007", "CATEGORY", "https://example.org/v/12-1.html"),
            ],
        )

    def test_literals_are_supplemental(self):
        with patch.object(probe, "SITE_DOMAINS", {"example.org"}):
            constants = ["https://example.org/", "https://images.example.org/"]
            tags, jobs = probe.classify(
                self.work, "L01-S001", site(""), {"state": "DEX"}, constants
            )
            self.assertIn("DEX_OTHER_REFERENCES", tags)
            self.assertEqual(jobs, [("L01-S001", "BASE", "https://example.org/")])
            _, jobs = probe.classify(
                self.work,
                "L01-S001",
                site("https://example.net"),
                {"state": "DEX"},
                constants,
            )
            self.assertEqual(jobs, [("L01-S001", "BASE", "https://example.net/")])

    def test_changed_plan_blocks_before_network(self):
        self.write_sites(site("https://example.org/"))
        offline = probe.run(self.work, self.root / "offline")
        self.assertEqual(offline["status"], {"NOT_REQUESTED": 1})
        with self.assertRaisesRegex(ValueError, "Review changed site list"):
            probe.run(self.work, self.root / "online", online=True)
        self.dns.assert_not_called()

    def test_private_dns_answer_blocks_entire_request(self):
        self.mock_http(200, b"unused")
        self.dns.return_value.append((None, None, None, None, ("127.0.0.1", 0)))
        self.assertEqual(
            probe.request("https://example.org/")["status"], "DNS_RESTRICTED"
        )
        self.get.assert_not_called()

    def test_redirect_never_followed(self):
        self.mock_http(302, b"")
        self.get.return_value = 302, {"Location": "https://other.example.org/"}, b""
        self.assertEqual(probe.request("https://example.org/")["status"], "HTTP_302")
        self.get.assert_called_once()

    def test_reuse_deduplication_and_no_body_in_report(self):
        self.write_sites(site("https://example.org/"), site("https://example.org/"))
        offline = probe.run(self.work, self.root / "offline")
        first = self.root / "first"
        self.mock_http(200, b"<html>fixture content</html>")
        with patch.object(probe, "REVIEWED", {offline["planDigest"]}):
            result = probe.run(self.work, first, online=True)
            self.assertEqual(result["status"], {"RESPONSE": 2})
            self.assertEqual(result["requests"], {"RESPONSE": 1})
            replay = probe.run(
                self.work, self.root / "replay", online=True, reuse=first
            )
            self.assertEqual(replay["reused"], 1)
        self.get.assert_called_once()
        for name in ("rows.jsonl", "requests.jsonl"):
            data = (first / name).read_text()
            self.assertNotIn("://", data)
            self.assertNotIn("fixture content", data)
        record = json.loads((first / "requests.jsonl").read_text())
        record["checkedAt"] = (datetime.now(UTC) - timedelta(days=2)).isoformat()
        (first / "requests.jsonl").write_text(json.dumps(record))
        self.assertEqual(probe.recent(first), {})

    def test_external_rules_bound_to_site_and_file(self):
        # Only a mocked rule is read. No network call is made to the fixture hostname.
        self.write_sites(site("https://szyyds.cn/demo.json"))
        dest = self.root / "rules"
        digest = probe.configs(self.work, dest)["digest"]
        data = json.dumps(
            {"分类链接": "https://example.org/list/{cateId}", "script": "ignored"}
        ).encode()
        self.mock_http(200, data)
        with patch.object(probe, "CONFIG_DIGEST", digest):
            probe.configs(self.work, dest, online=True)
            rows, jobs = probe.collect(self.work, configs=dest)
            self.assertIn("EXTERNAL_REVIEW", rows["L01-S001"]["tags"])
            self.assertEqual(jobs, [])
            with patch.object(
                probe, "EXTERNAL", {"L01-S001": probe.sha(b"https://example.org/")}
            ):
                rows, jobs = probe.collect(self.work, configs=dest)
                self.assertEqual(
                    jobs, [("L01-S001", "EXTERNAL_BASE", "https://example.org/")]
                )
                self.assertEqual(rows["L01-S001"]["config"]["status"], "JSON")
            (dest / probe.sha(data)).write_bytes(b"{}")
            with self.assertRaisesRegex(ValueError, "Cached rule changed"):
                probe.collect(self.work, configs=dest)
        self.get.assert_called_once()

    def test_missing_scripts_never_guess_script_origins(self):
        self.write_sites(
            {**site("./rule.js"), "api": "./runtime.js"},
            site("https://example.org/"),
        )
        packages = [
            {
                "ids": ["L01-S001"],
                "state": "NOT_REQUESTED",
                "urlSha": "a" * 64,
                "digest": "",
            }
        ]
        (self.work / "packages.json").write_text(json.dumps(packages))
        rows, jobs = probe.collect(self.work)
        self.assertIn("SCRIPT_UNAVAILABLE", rows["L01-S001"]["tags"])
        self.assertEqual(jobs, [("L01-S002", "BASE", "https://example.org/")])
        self.assertFalse((self.work / "deps").exists())
