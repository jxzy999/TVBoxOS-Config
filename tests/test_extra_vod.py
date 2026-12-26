import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from audit_tools import extra_vod as extra
from audit_tools.catalog_probe import choose
from audit_tools.release import read


def site(sid):
    return {"name": sid, "key": sid, "type": 1, "api": "https://example.org/" + sid}


def fixture():
    ids = "abcdefg"
    sites = {key: site(key) for key in ids}
    metrics = {
        key: {
            "id": key,
            "success": 3,
            "fingerprint": key,
            "direct": True,
            "medianMs": 40,
            "failures": [],
        }
        for key in ids
    }
    details = [
        {"id": key, "status": "DETAIL_SCHEMA_MATCH", "directMediaUrls": 2}
        for key in ids
    ]
    hls = [
        {
            "ids": ["a", "b"],
            "status": "MEDIA",
            "recheck": "MEDIA",
            "ms": 234,
            "recheckMs": 300,
            "sample": "one",
        }
    ]
    return metrics, sites, details, hls


class ExtraVod(unittest.TestCase):
    def test_exclude_plugins_and_drives(self):
        for changes in [
            {"type": 3},
            {"type": True},
            {"api": "csp_Test"},
            {"jar": "https://example.org/ok.jar"},
            {"name": "夸克云盘"},
            {"ext": "https://example.org"},
            {"api": "http://127.0.0.1/test"},
        ]:
            self.assertFalse(extra.eligible({**site("a"), **changes}))
        self.assertTrue(extra.eligible(site("a")))

    def test_identity_and_evidence(self):
        metrics, sites, details, hls = fixture()
        sites["c"]["api"] = sites["a"]["api"]
        metrics["d"]["fingerprint"] = "b"
        details[4]["status"] = "DRIVE_DEPENDENCY"
        metrics["f"]["success"] = 1
        selected, rows = extra.choose(metrics, sites, details, hls)
        self.assertEqual(selected, ["a", "b", "g"])
        self.assertEqual(rows["c"]["duplicate"], "a")
        self.assertEqual(rows["d"]["duplicate"], "b")
        self.assertEqual(rows["g"]["passed"], 0)

    def test_short_drama_numeric_ids_and_titles(self):
        self.assertTrue(choose([("42", "短剧", "爽文短剧", [])]))
        self.assertFalse(choose([("42&foo=1", "短剧", "爽文短剧", [])]))
        self.assertFalse(choose([("42", "音乐", "爽文短剧", [])]))

    def test_preview_separates_uncertain_sites_and_keeps_live(self):
        metrics, sites, details, hls = fixture()
        hls.append(
            {
                "ids": ["c"],
                "status": "MEDIA",
                "recheck": "MASTER",
                "ms": 200,
                "recheckMs": 200,
                "sample": "two",
            }
        )
        hls.append(
            {
                "ids": ["d"],
                "status": "MASTER",
                "recheck": "MASTER",
                "ms": 6000,
                "recheckMs": 200,
                "sample": "three",
            }
        )
        live = [("live", "频道", "https://example.org/live.m3u8", True, {})]
        with TemporaryDirectory() as dst:
            out = Path(dst)
            result = extra.build(
                out,
                (metrics, sites, {}, live),
                {},
                {"attempts": [], "details": details, "hls": hls},
            )
            self.assertEqual(result["strict"]["vod"], 2)
            self.assertEqual(result["expanded"]["vod"], 7)
            for mode in ("expanded", "strict"):
                cfg = read(out / mode / "config.json")
                keys = [x["key"] for x in cfg["sites"]]
                self.assertEqual(len(keys), len(set(keys)))
                self.assertEqual(result[mode]["channels"], 1)
                self.assertEqual(result[mode]["self"], 2)
                self.assertIn(
                    "https://example.org/live.m3u8",
                    (out / mode / "selected.m3u").read_text(),
                )
                self.assertEqual(cfg["parses"], [])
