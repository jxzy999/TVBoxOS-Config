import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from audit_tools.shortlist import compare, rank, stable
from audit_tools.unix_manifest import allowed, inspect
from discovery.drive import drive_class
from discovery.static_feed import _clean_line


class Selection(unittest.TestCase):
    def test_drive(self):
        for data in [
            {"name": "夸克 • 网盘"},
            {"name": "百度网盘授权"},
            {"api": "csp_PanBaidu"},
            {"ext": {"Cloud-drive": {}}},
            {"api": "csp_Quark"},
            {"api": "csp_MyDriveGuard"},
            {"api": "https://example.org/vod?type=dquark"},
            {"ext": "https://example.org/vod?x=1&type=Quark&pg=2"},
            {"ext": "https%3A%2F%2Fpan.quark.cn%2Fs%2Fexample"},
            {"api": "https://pan.baidu.com/s/test"},
            {"name": "百度资源", "ext": {"url": "https://www.alipan.com/s/test"}},
        ]:
            self.assertTrue(drive_class(data), data)
        for name in ["百度资源", "4K原盘", "腾讯视频", "移动电视", "百度", "光盘"]:
            self.assertFalse(drive_class({"name": name, "api": "https://example.org/z"}))

    def test_drive_not_in_static_feed(self):
        address = "https://example.org/config"
        source = {"type": 1, "key": "a", "name": "百度网盘", "api": "https://example.org/vod"}
        record = {
            "root": address,
            "url": address,
            "entry": address,
            "config": {"sites": [source], "lives": [], "parses": []},
        }
        self.assertIsNone(_clean_line(record))

    def test_groups(self):
        entries = []
        for i, ext in enumerate(["a", "a", "b", "a"]):
            entries.append(
                (
                    str(i),
                    "sites",
                    {"type": 3, "name": "test", "api": "csp_X", "ext": ext},
                    "",
                    {"digest": "x" if i < 3 else "y"},
                )
            )
        with TemporaryDirectory() as temp:
            counts = compare(entries, Path(temp))
        self.assertEqual(
            counts["groups"], {"object": 2, "typeApi": 1, "typeApiExt": 2, "typeApiExtDependency": 3}
        )

    def test_manifests(self):
        self.assertEqual(inspect(b"#EXTM3U\n#EXTINF:5,\nabc.ts"), "MEDIA")
        self.assertEqual(inspect(b"#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=500\n480.m3u8"), "MASTER")
        for body in [b"<html>", b"#EXTM3U\n#EXTINF:5,", b"#EXTM3U\n#EXT-X-STREAM-INF:foo\n<script>"]:
            self.assertNotIn(inspect(body), ["MASTER", "MEDIA"])
        self.assertFalse(stable({"status": "MEDIA"}))
        self.assertFalse(stable({"status": "MEDIA", "recheck": "HTTP_403"}))
        for url in [
            "https://example.org/sample.m3u8?token=1",
            "https://127.0.0.1/test.m3u8",
            "http://example.org/a.m3u8",
            "https://example.org/a.mp4",
            "https://example.org/../a.m3u8",
        ]:
            self.assertFalse(allowed(url, {"example.org", "127.0.0.1"}))

    def test_rank_dedup_and_skip(self):
        keys = ["a", "b", "c", "d", "e", "f"]
        samples = {k: (f"https://example.org/{k}.m3u8", [(k, "A" if k == "b" else k)]) for k in keys}
        events = [
            {"sample": k, "ids": [k], "status": "MEDIA", "recheck": "MEDIA", "ms": 200, "recheckMs": 200}
            for k in keys
        ]
        metrics = {k: {"direct": True, "success": 3, "medianMs": 200, "fingerprint": k} for k in keys}
        entries = {k: {"item": {"name": k}, "section": "sites"} for k in keys}
        metrics["a"]["success"] = 2
        entries["c"]["item"]["name"] = "网盘"
        events[3]["recheck"] = "HTTP_403"
        events[4]["ms"] = 6000
        self.assertEqual([r[0] for r in rank(events, samples, metrics, entries, 100)], ["b", "f"])
        self.assertEqual(len(rank(events, samples, metrics, entries, 1)), 1)
        with self.assertRaises(ValueError):
            rank(events[:-1], samples, metrics, entries, 100)
