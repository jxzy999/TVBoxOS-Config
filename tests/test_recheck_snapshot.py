"""Check the published evidence offline, including duplicates and retry accounting."""

import json
import unittest
from collections import Counter

from audit_tools.recheck import ROOT, index, json_lines, outcome, table

DIR = ROOT / "recheck"


class Snapshot(unittest.TestCase):
    def test_accounting(self):
        original = table(ROOT / "resources.csv")
        sites = table(DIR / "sites.csv")
        drive = table(DIR / "drive.csv")
        picks = table(DIR / "picks.csv")
        rows = index(json_lines(DIR / "evidence.jsonl"))
        report = json.loads((DIR / "summary.json").read_text())
        self.assertEqual(set(sites) | set(drive), set(original))
        self.assertFalse(set(sites) & set(drive))
        self.assertEqual(set(sites), set(rows))
        self.assertEqual((len(sites), len(drive)), (report["checked"], report["drive"]))
        self.assertEqual(
            set(picks),
            {
                k
                for k, v in rows.items()
                if v["tier"] in {"清单两测通过", "仅目录与直链"}
            },
        )
        for sid, r in rows.items():
            self.assertEqual(r["hash"], original[sid]["资源指纹"])
            self.assertEqual(r["tier"], sites[sid]["入选分级"])
            if sid in picks:
                self.assertGreaterEqual(int(picks[sid]["三轮成功数"]), 2)
                self.assertEqual(
                    int(picks[sid]["清单两测通过"]) > 0, r["tier"] == "清单两测通过"
                )
                self.assertEqual(picks[sid]["实播状态"], "待实播")
        self.assertEqual(Counter(r["kind"] for r in rows.values()), report["kinds"])
        self.assertEqual(Counter(r["tier"] for r in rows.values()), report["tiers"])
        self.assertEqual(
            Counter(r["status"] for r in rows.values() if "code" in r),
            report["dexStatus"],
        )

    def test_retries_and_script_comparison(self):
        records = json_lines(DIR / "evidence.jsonl")
        stats = json.loads((DIR / "summary.json").read_text())
        repeated = 0
        matches = 0
        for r in records:
            if "code" in r:
                self.assertGreaterEqual(r["attempts"], 1)
                self.assertEqual(outcome(r["runtime"]), r["status"])
                if "earlier" in r:
                    self.assertEqual(r["earlier"][0]["error"], "TIMEOUT")
                    self.assertEqual(r["runtime"]["budgetMs"], 12000)
                    repeated += 1
                if r["runtime"]:
                    self.assertEqual(r["code"]["dep"], r["runtime"]["dep"])
            if r.get("jsMenu", {}).get("groups"):
                self.assertEqual(
                    r["jsMenu"]["groups"],
                    r.get("diagnostic", r["script"])["homeClasses"],
                )
                matches += 1
        self.assertEqual(repeated, stats["timeoutsFirst"])
        self.assertEqual(matches, stats["unixScripts"]["countsVsAndroid"]["match"])

    def test_app_imports(self):
        counts = Counter(v["入选分级"] for v in table(DIR / "picks.csv").values())
        data = json.loads((DIR / "android-import.json").read_text())
        self.assertFalse(data["onlinePlaybackTested"])
        results = index(data["results"], "edition")
        self.assertEqual(results["expanded"]["siteCount"], sum(counts.values()))
        self.assertEqual(results["strict"]["siteCount"], counts["清单两测通过"])
        for row in results.values():
            self.assertTrue(row["cacheExactlyMatchesResolvedConfig"])
            self.assertTrue(row["liveRelativeAddressResolved"])
