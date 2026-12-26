import json
import unittest

from . import dex_archive, host_evidence, runtime


class HostTests(unittest.TestCase):
    def setUp(self):
        self.event = dict(via="https", host="media.example.org", stage="resolve", count=1)
        self.raw = dict(
            id="L01-S001",
            hash="1" * 64,
            dep="2" * 64,
            profile="3" * 64,
            ms=10,
            at="2026-12-26T00:00:00+00:00",
            start="2026-12-26T00:00:00+00:00",
            jvm=dict(entry="OK", init="OK"),
            attempts=[self.event],
        )

    def test_no_addresses_in_git(self):
        out = dex_archive.observation(self.raw)
        summary = host_evidence.summary(out, "100-probe")
        self.assertEqual(summary["主机线索数"], "1")
        self.assertEqual(summary["播放解析"], out["attempts"][0]["hostHash"][:12])
        self.assertNotIn("example", json.dumps([out, summary]))
        joined = host_evidence.private_rows([self.raw], {out["id"]: out}, {out["id"]: {"media.example.org"}})
        self.assertEqual(joined[0]["同一条目命中原有候选"], "是")
        with self.assertRaises(ValueError):
            host_evidence.private_rows([dict(self.raw, profile="0" * 64)], {out["id"]: out}, {})

    def test_no_host_leak_and_no_unreviewed_fields(self):
        for host in (
            "example.org/path",
            "1.2.3.4",
            "host.example.org?token",
            "me@example.org",
            "foo:9978",
            "host.local",
            "private.internal",
            "Authorization.example.org",
            "secret" + "a" * 50 + ".org",
        ):
            self.assertEqual(runtime.attempts([dict(self.event, host=host)]), [])
        for data in (
            dict(self.event, body="x"),
            dict(self.event, count=True),
            dict(self.event, stage="raw"),
            dict(self.event, count=1000),
            {},
            {"stage": []},
        ):
            with self.assertRaises(ValueError):
                dex_archive.observation(dict(self.raw, attempts=[data]))
        self.assertEqual(runtime.attempts([dict(self.event, params="private")]), [self.event])
        self.assertEqual(
            runtime.clean(json.dumps(self.raw["jvm"] | {"attempts": [self.event]})), self.raw["jvm"]
        )

    def test_counts_are_unique_hosts_not_packets(self):
        row = dex_archive.observation(
            dict(self.raw, attempts=[self.event, dict(self.event, count=30, via="dns")])
        )
        self.assertEqual(host_evidence.summary(row, "one")["主机线索数"], "1")
        self.assertNotIn(
            "attempts", dex_archive.observation({k: v for k, v in self.raw.items() if k != "attempts"})
        )
