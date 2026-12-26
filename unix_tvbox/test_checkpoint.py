import tempfile
import unittest
from pathlib import Path

from . import checkpoint, history, ott, pending
from .sources import Source


class BatchTest(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.out = Path(td.name)
        self.s = Source(
            "L05-S001",
            "sites",
            dict(type=3, api="csp_HBOttLiveCAT", name="公开频道", ext="https://live.example.org/live.m3u"),
            "a" * 64,
        )
        queue = dict.fromkeys(pending.FIELDS, "")
        queue.update(id=self.s.id, hash=self.s.digest)
        history._write(self.out / pending.QUEUE, pending.FIELDS, [queue])
        d = dict.fromkeys(history.DECISION, "")
        d.update(id=self.s.id, hash=self.s.digest, decision="待适配")
        accepted = dict(
            d, id="L05-S002", hash="b" * 64, decision="验收通过", successAt="2026-12-26T00:00:00Z"
        )
        history._write(self.out / history.TABLE, history.DECISION, [d, accepted])

    def test_no_promotion_and_history(self):
        p = ott.compile_rule(self.s)
        a = checkpoint.observation(
            self.s,
            "live.m3u",
            "离线重放",
            {"play": {"status": "OK", "url": "private"}, "ignored": {"link": "private"}},
            "样片",
            rule=p,
        )
        rec = checkpoint.archive(self.out, "001-test", [a])
        self.assertEqual(rec["added"], 1)
        self.assertEqual(checkpoint.archive(self.out, "001-test", [a])["added"], 0)
        _, [row, other] = history._read(self.out / history.TABLE)
        self.assertEqual((row["decision"], row["successAt"], row["checkedAt"]), ("待适配", "", ""))
        self.assertEqual(other["successAt"], "2026-12-26T00:00:00Z")
        self.assertNotIn("private", (self.out / "batches/001-test.json").read_text())
        with self.assertRaises(ValueError):
            checkpoint.archive(self.out, "002-test", [dict(a, id=other["id"], hash=other["hash"])])
        with self.assertRaises(ValueError):
            checkpoint.archive(self.out, "002-test", [dict(a, hash="c" * 64)])
        self.assertEqual(len(history._read(self.out / history.HISTORY)[1]), 1)
        self.assertFalse((self.out / "batches/002-test.json").exists())

    def test_native_list_without_headers_or_external_code(self):
        plan = ott.compile_rule(self.s)
        expected = dict(name="公开频道", type=0, url=self.s.item["ext"], playerType=2)
        self.assertEqual(ott.native(plan), expected)
        with self.assertRaises(ValueError):
            ott.native(dict(plan, api="unknown"))
        self.s.item["header"] = {"user": "private"}
        self.assertIsNone(ott.compile_rule(self.s))
        del self.s.item["header"]
        for e in [
            "https://a.example.org/x.m3u?key=abc",
            "file:///bad",
            "http://127.0.0.1/l.m3u",
            "https://a.example.org/a.zip",
        ]:
            self.s.item["ext"] = e
            self.assertIsNone(ott.compile_rule(self.s))

    def test_shared_clip_not_a_pass(self):
        plan = ott.compile_rule(self.s)

        class Cache:
            def get(self, url, limit):
                return '#EXTM3U\n#EXTINF:-1 group-title="4K",4K测试\nhttps://a.example.org/sample.m3u8\n'.encode()

        stages, urls = ott.probe(plan, Cache())
        self.assertEqual(stages["resolve"]["tests"], 1)
        self.assertEqual(urls, [])
        self.assertEqual(stages["resolve"]["status"], "NO_ROUTE")
