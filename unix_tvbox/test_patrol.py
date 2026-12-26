"""Synthetic probes and an end-to-end local fixture run. Never contact a site."""

import csv
import fcntl
import hashlib
import io
import json
import shutil
import tempfile
import unittest
from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from unix_tvbox import demo, history, patrol
from unix_tvbox.sources import Source


def site(api=demo.ROOT + "vod", **fields):
    item = {"key": "qa", "api": api, "type": 1, **fields}
    return Source("L01-S001", "sites", item, patrol._digest(item))


def result(day, prior=None, *, online=True, source=None, **stages):
    source = source or site()
    row = {
        "at": f"2026-12-{day:02d}T02:03:04+00:00",
        "adapter": "CMS",
        "id": source.id,
        "hash": source.digest,
        "kind": source.kind,
        "name": "qa",
        "stages": {key: {"status": value} for key, value in stages.items()},
    }
    previous = {prior["id"]: prior} if prior else {}
    return patrol.compare([source], [row], previous, online, row["at"])[0]


class PatrolTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.state = self.root / "state"
        self.ledger = self.root / "ledger"
        for target in ("socket.getaddrinfo", "socket.socket.connect"):
            guard = patch(target, side_effect=AssertionError("unexpected network access"))
            guard.start()
            self.addCleanup(guard.stop)

    def fixtures(self, cfg, replies, name):
        out = self.root / name
        with redirect_stdout(io.StringIO()):
            code = patrol.cli(
                [
                    "--state",
                    str(self.state),
                    "--out",
                    str(out),
                    "--fixtures",
                    str(replies),
                    "--config",
                    str(cfg),
                    "--ledger",
                    str(self.ledger),
                ]
            )
        self.assertEqual(code, 0)
        self.assertFalse(self.ledger.exists())
        self.assertFalse((self.state / "online").exists())
        self.assertTrue((out / "复核报告.html").is_file())
        with (out / "巡检回归.csv").open(encoding="utf-8-sig") as f:
            csv_rows = list(csv.DictReader(f))
        data = (out / "patrol.json").read_text()
        self.assertNotIn("tvbox.invalid", data)
        doc = json.loads(data)
        self.assertEqual([r["稳定编号"] for r in csv_rows], [r["id"] for r in doc["rows"]])
        self.assertEqual(doc["mode"], "fixtures")
        self.assertTrue(all(r["at"] and r["advice"] for r in doc["rows"]))
        return doc

    @unittest.skipUnless(
        all(shutil.which(x) for x in ("ffmpeg", "ffprobe", "prlimit", "bwrap")),
        "requires the Linux video decoder sandbox",
    )
    def test_full_report_tracks_mixed_feed_without_live_network_or_ledger(self):
        config = demo.generate(self.root)
        replies = self.root / "replies"
        doc = json.loads(config.read_bytes())
        doc["lives"] = [{"name": "新闻", "channels": [{"name": "新闻", "urls": [demo.STREAM]}]}]
        doc["parses"] = [{"name": "模板", "type": 1, "url": demo.ROOT + "parse?url="}]
        config.write_text(json.dumps(doc))
        first = self.fixtures(config, replies, "r1")
        self.assertEqual(first["changes"], {"ADDED": 5})
        self.assertTrue(all(row["result"] == "DECODED" for row in first["rows"][:3]))
        self.assertEqual(first["rows"][-1]["result"], "TEMPLATE_ONLY")
        self.assertEqual(first["rows"][-2]["kind"], "lives")
        doc["sites"].reverse()
        doc["sites"].pop()
        doc["sites"][0]["searchable"] = 0
        config.write_text(json.dumps(doc))
        second = self.fixtures(config, replies, "r2")
        self.assertEqual(second["previousBatch"], first["batch"])
        self.assertEqual(second["changes"], {"CONFIG_CHANGED": 1, "REMOVED": 1})
        self.assertEqual(second["rows"][0]["id"], first["rows"][2]["id"])
        self.assertEqual(second["rows"][-1]["id"], first["rows"][0]["id"])
        self.assertEqual(len(list(self.state.rglob("*.json"))), 2)

    def test_remote_config_fixture_and_incomplete_feed_preserve_history(self):
        url = demo.ROOT + "config.json"
        replies = self.root / "replies"
        replies.mkdir()
        file = replies / (hashlib.sha256(url.encode()).hexdigest() + ".bin")
        file.write_text(json.dumps({"sites": [{"api": demo.ROOT + "untrusted.py", "type": 3}]}))
        report = self.fixtures(url, replies, "r1")
        self.assertEqual(report["rows"][0]["stages"]["home"], "NO_SCRIPT")
        file.write_text(json.dumps({"urls": ["missing.json"]}))
        with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
            self.fixtures(url, replies, "r2")
        self.assertEqual(len(list(self.state.rglob("*.json"))), 1)

    def test_actual_entry_gone_on_three_utc_dates_only_and_interruption_resets(self):
        old = None
        for batch, (day, total) in enumerate(((1, 1), (1, 1), (2, 2), (4, 3)), 1):
            old = result(day, old, home="HTTP_404")
            self.assertEqual(old["failureDays"], total)
            self.assertEqual(old["failureBatches"], batch)
            self.assertEqual(old["delistSuggested"], total >= 3)
        for reason in ("HTTP_403", "HTTP_429", "DNS_ERROR", "TIMEOUT", "HTTP_503", "EMPTY"):
            temp = result(5, old, home=reason)
            self.assertFalse(temp["delistSuggested"])
            self.assertEqual(result(6, temp, home="HTTP_410")["failureDays"], 1)
        self.assertEqual(result(5, old, online=False, home="HTTP_410")["failureDays"], 0)
        self.assertEqual(result(5, old, home="HTTP_410", search="EMPTY")["failureDays"], 0)
        self.assertEqual(result(5, old, home="HTTP_410", source=site(name="new"))["failureDays"], 1)
        self.assertFalse(result(5, old, home="OK", play="HTTP_410")["delistSuggested"])

    def test_search_regression_recovery_and_disabled_search(self):
        initial = result(1, home="OK", search="OK", resolve="OK", play="OK")
        failed = result(2, initial, home="OK", search="HTTP_503", resolve="NEEDS_PARSE")
        self.assertEqual(failed["result"], "RESOLVE_FAILED")
        self.assertIn("SEARCH_REGRESSION", failed["changes"])
        self.assertEqual(failed["stageChanges"]["search"], ["OK", "HTTP_503"])
        self.assertIn("RESOLVE_REGRESSION", failed["changes"])
        recovered = result(3, failed, home="OK", search="OK", resolve="OK", play="OK")
        self.assertIn("RECOVERED", recovered["changes"])
        self.assertIn("SEARCH_RECOVERED", recovered["changes"])
        disabled = result(4, recovered, source=site(searchable=0), home="OK", search="HTTP_404", play="OK")
        self.assertNotIn("SEARCH_REGRESSION", disabled["changes"])
        self.assertEqual(disabled["stages"]["search"], "DISABLED")
        for kw in ({"play": "TIMEOUT"}, {"manifest": "HTTP_404", "play": "SKIPPED"}):
            issue = result(5, recovered, home="OK", resolve="OK", **kw)
            self.assertEqual(issue["result"], "PLAY_FAILED")
            self.assertFalse(issue["delistSuggested"])

    def test_public_entry_filter_and_key_api_binding(self):
        basic = site()
        self.assertTrue(patrol._public(basic))
        self.assertFalse(patrol._public(site("http://127.0.0.1/vod")))
        self.assertFalse(patrol._public(site(token="private")))
        initial = patrol.identities([basic])
        self.assertNotEqual(initial, patrol.identities([site(key="changed")]))
        self.assertNotEqual(initial, patrol.identities([site(demo.ROOT + "changed")]))
        self.assertEqual(initial, patrol.identities([site(name="renamed")]))

    def append_batch(self, sites, when, bad=None, *, remote=None, mode="online"):
        # Synthetic data only. Exercise the same evidence comparison, not the
        # HTTP transport or the repository's publication code.
        scope = patrol._digest(remote or patrol.promote.TARGET)
        folder = self.state / mode / scope
        folder.mkdir(parents=True, exist_ok=True)
        files = sorted(folder.glob("*.json"))
        prior = json.loads(files[-1].read_text()) if files else {}
        previous = {r["id"]: r for r in prior.get("rows", []) if r["result"] != "REMOVED"}
        at = when.isoformat()
        sources = []
        rows = []
        for index, item in enumerate(sites, 1):
            entry = Source(f"L01-S{index:03d}", "sites", item, patrol._digest([item, ""]))
            sources.append(entry)
            home = (bad or {}).get(item["key"], "OK")
            statuses = (
                {
                    "home": home,
                    "category": "NO_ID",
                    "search": "DISABLED",
                    "detail": "NO_ID",
                    "resolve": "NO_ID",
                }
                if home != "OK"
                else {
                    "home": "OK",
                    "search": "DISABLED",
                    "detail": "OK",
                    "resolve": "OK",
                    "manifest": "OK",
                    "play": "OK",
                }
            )
            rows.append(
                {
                    "at": at,
                    "id": entry.id,
                    "kind": entry.kind,
                    "adapter": "CMS",
                    "hash": entry.digest,
                    "name": item["name"],
                    "stages": {k: {"status": v} for k, v in statuses.items()},
                }
            )
        observed = patrol.compare(sources, rows, previous, mode == "online", at)
        batch = when.strftime("%Y%m%dT%H%M%S%fZ") + "-0123456789ab"
        data = {
            "mode": mode,
            "subscriptionHash": scope,
            "batch": batch,
            "previousBatch": prior.get("batch", ""),
            "startedAt": at,
            "finishedAt": at,
            "rows": observed,
            "results": Counter(r["result"] for r in observed),
        }
        patrol._record(folder, batch, data)
        return folder / (batch + ".json")

    @staticmethod
    def managed(count=4):
        items = []
        for i in range(count):
            api = demo.ROOT + f"cms/{i}"
            key = "x3_cms_" + hashlib.sha256(api.encode()).hexdigest()[:16]
            items.append(
                {
                    "api": api,
                    "name": f"测试{i}",
                    "key": key,
                    "type": 1,
                    "searchable": 0,
                    "quickSearch": 0,
                    "filterable": 0,
                }
            )
        return items

    def test_official_three_date_streak_with_reorder_recovery_and_removal(self):
        sites = self.managed()
        uid = patrol.site_uid(sites[0])
        at = datetime.now(UTC) - timedelta(minutes=10)
        for n in (3, 2, 1):
            self.append_batch(
                sites[n:] + sites[:n],
                at - timedelta(days=n - 1),
                {sites[0]["key"]: "HTTP_410" if n == 2 else "HTTP_404"},
            )
            if n > 1:
                self.assertEqual(patrol.confirmed_retirements(self.state, sites), [])
        self.assertEqual(patrol.confirmed_retirements(self.state, sites), sites[:1])
        self.assertEqual(patrol.failures(self.state), {uid})
        self.assertEqual(patrol.confirmed_retirements(self.state, sites[:1]), [])
        self.assertEqual(patrol.confirmed_retirements(self.state, sites[:3]), [])
        changed = [dict(sites[0], name="新名字"), *sites[1:]]
        self.assertEqual(patrol.confirmed_retirements(self.state, changed), [])
        for n in (1, 2):
            self.append_batch(sites[1:], at + timedelta(minutes=n))
            self.assertEqual(patrol.failures(self.state), {uid})
            self.assertEqual(patrol.confirmed_retirements(self.state, sites), [])
        self.append_batch(sites, at + timedelta(minutes=3))
        self.assertEqual(patrol.failures(self.state), set())
        self.assertEqual(patrol.confirmed_retirements(self.state, sites), [])

    def test_only_native_managed_eligible_and_never_large_reduction(self):
        sites = self.managed(6)
        sites[1]["key"] = "x3_L05-S013"
        sites[2]["key"] = "x3_cms_ffffffffffffffff"
        sites[3]["type"] = 3
        sites[4]["key"] = "third-party"
        bad = {s["key"]: "HTTP_410" for s in sites[:-1]}
        now = datetime.now(UTC) - timedelta(minutes=1)
        for day in (2, 1, 0):
            self.append_batch(sites, now - timedelta(days=day), bad)
        self.assertEqual(patrol.confirmed_retirements(self.state, sites), sites[:1])
        self.assertEqual(patrol.failures(self.state), {patrol.site_uid(sites[0])})
        self.state = self.root / "large"
        bad[sites[-1]["key"]] = "HTTP_404"
        for day in (2, 1, 0):
            self.append_batch(sites, now - timedelta(days=day), bad)
        self.assertEqual(patrol.confirmed_retirements(self.state, sites), [])

    def test_no_retirement_from_redirected_offline_stale_or_repeated_day_evidence(self):
        sites = self.managed()
        bad = {sites[0]["key"]: "HTTP_404"}
        now = datetime.now(UTC) - timedelta(minutes=1)
        for day in (2, 1, 0):
            self.append_batch(sites, now - timedelta(days=day), bad, mode="fixtures")
            self.append_batch(sites, now - timedelta(days=day), bad, remote=demo.ROOT + "other.json")
        self.assertFalse(patrol.failures(self.state))
        self.assertFalse(patrol.confirmed_retirements(self.state, sites))
        for day in (4, 3, 2):
            self.append_batch(sites, now - timedelta(days=day), bad)
        self.assertFalse(patrol.confirmed_retirements(self.state, sites))
        self.append_batch(sites, now - timedelta(days=1), {sites[0]["key"]: "TIMEOUT"})
        for seconds in (10, 5, 0):
            self.append_batch(sites, now - timedelta(seconds=seconds), bad)
        self.assertFalse(patrol.confirmed_retirements(self.state, sites))

    def test_no_retirement_with_incomplete_or_inconsistent_history(self):
        sites = self.managed()
        now = datetime.now(UTC) - timedelta(minutes=1)
        files = [
            self.append_batch(sites, now - timedelta(days=i), {sites[0]["key"]: "HTTP_404"})
            for i in (2, 1, 0)
        ]
        self.assertEqual(patrol.confirmed_retirements(self.state, sites), sites[:1])
        for path, key, value in [
            (files[-1], "failureDays", 9),
            (files[1], "managed", False),
            (files[0], "hash", "bad"),
            (files[1], "kind", "lives"),
            (files[1], "previousAt", ""),
            (files[1], "stage", "manifest"),
        ]:
            orig = path.read_bytes()
            doc = json.loads(orig)
            doc["rows"][0][key] = value
            path.write_text(json.dumps(doc))
            self.assertEqual(patrol.confirmed_retirements(self.state, sites), [], key)
            path.write_bytes(orig)
        with (files[0].parent / ".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertEqual(patrol.confirmed_retirements(self.state, sites), [])
            with self.assertRaises(ValueError):
                patrol.failures(self.state)
        self.assertEqual(patrol.confirmed_retirements(self.state, sites), sites[:1])
        files[1].rename(self.root / "unavailable.json")
        self.assertEqual(patrol.confirmed_retirements(self.state, sites), [])
        with self.assertRaises(ValueError):
            patrol.failures(self.state)

    def test_history_only_synthetic_online_records_and_no_decisions(self):
        self.ledger.mkdir()
        table = self.ledger / history.TABLE
        table.write_bytes(b"unchanged")
        record = result(1, home="OK", resolve="OK", play="OK")
        doc = {"mode": "online", "batch": "test", "rows": [record]}
        patrol._append_history(self.ledger, doc)
        patrol._append_history(self.ledger, doc)
        self.assertEqual(table.read_bytes(), b"unchanged")
        with (self.ledger / history.HISTORY).open(encoding="utf-8-sig") as f:
            events = list(csv.DictReader(f))
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["id"], record["id"])
        self.assertEqual(events[0]["hash"], record["hash"])
        self.assertEqual(events[0]["mode"], "patrol")
        self.assertTrue(all(events[0].values()))


if __name__ == "__main__":
    unittest.main()
