"""All fixtures are synthetic and local, including duplicate report copies."""

import csv
import json
import tempfile
import unittest
from pathlib import Path

from . import history

HASH = "b" * 64
WHEN = "2026-12-25T16:31:44Z"
EVENT = dict(id="P-test", hash=HASH, at=WHEN, mode="patrol", result="OK", stage="play", batch="run-1")
DECISION = dict(
    id="P-test",
    hash=HASH,
    ruleHash="a" * 64,
    decision="已通过",
    reason="测试",
    checkedAt=WHEN,
    successAt=WHEN,
)


class HistoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.resources = self.folder / "resources.csv"
        self.events = self.folder / history.HISTORY
        self.table = self.folder / history.TABLE

    def read(self, path):
        with path.open(encoding="utf-8-sig", newline="") as stream:
            return list(csv.DictReader(stream))

    def baseline(self):
        self.resources.write_text(
            "条目ID,名称,资源指纹\nP-test,原名," + HASH + "\nP-other,保留," + HASH + "\n",
            encoding="utf-8-sig",
        )

    def test_utc_append_idempotent_event_only(self):
        first = history.update(self.folder, [EVENT, dict(EVENT, at="2026-12-26T00:31:44+08:00")], [DECISION])
        self.assertEqual(first["added"], 1)
        self.assertEqual(self.read(self.events), [EVENT])
        prior = self.events.read_bytes()
        again = history.update(self.folder, [EVENT], [DECISION])
        self.assertEqual(again["added"], 0)
        self.assertEqual(self.events.read_bytes(), prior)
        other = dict(EVENT, id="NEW", batch="run-2", note="ignore")
        history.update(self.folder, [other], [])
        self.assertTrue(self.events.read_bytes().startswith(prior))
        self.assertEqual(len(self.read(self.events)), 2)
        self.assertEqual(self.read(self.table), [DECISION])
        self.assertFalse(self.resources.exists())

    def test_exact_pair_and_no_new_rows(self):
        self.baseline()
        before = self.resources.read_bytes()
        changed = dict(DECISION, hash="e" * 64)
        extra = dict(DECISION, id="new")
        history.update(self.folder, [], [changed, extra])
        self.assertEqual(self.resources.read_bytes(), before)
        self.assertEqual(self.read(self.table), [changed, extra])
        stats = history.update(self.folder, [], [changed, DECISION, extra])
        self.assertEqual(stats["updated"], 1)
        self.assertEqual(len(self.read(self.table)), 3)
        original, untouched = self.read(self.resources)
        self.assertEqual(list(original)[:3], ["条目ID", "名称", "资源指纹"])
        self.assertEqual(original["名称"], "原名")
        self.assertEqual(original["通用核验结论"], "已通过")
        self.assertEqual(untouched["通用核验结论"], "")
        self.assertEqual(untouched["名称"], "保留")
        self.assertEqual(history.update(self.folder, [], [changed, DECISION, extra])["updated"], 0)

    def test_reuse_failure_and_older_result(self):
        self.baseline()
        history.update(self.folder, [], [DECISION])
        reused = dict(DECISION, reason="复用", checkedAt="", successAt="")
        history.update(self.folder, [dict(EVENT, at="2026-12-28T10:00:00Z", mode="离线重放")], [reused])
        self.assertEqual(self.read(self.table)[0], dict(DECISION, reason="复用"))
        failed = dict(DECISION, checkedAt="2026-12-29T16:00:00Z", successAt="", decision="失败")
        history.update(self.folder, [], [failed])
        history.update(self.folder, [], [DECISION])
        item = self.read(self.resources)[0]
        self.assertEqual(item["最近实测时间UTC"], failed["checkedAt"])
        self.assertEqual(item["最近成功时间UTC"], WHEN)
        self.assertEqual(item["通用核验结论"], "失败")
        self.assertEqual(self.read(self.table)[0], dict(failed, successAt=WHEN))

    def test_reject_bad_inputs_before_changes(self):
        self.baseline()
        before = self.resources.read_bytes()
        for event in [
            dict(EVENT, at="2025-01-01T00:00:00"),
            dict(EVENT, at=""),
            dict(EVENT, result="https://localhost/"),
            dict(EVENT, stage=None),
        ]:
            with self.assertRaises(ValueError):
                history.update(self.folder, [event], [DECISION])
        with self.assertRaises(ValueError):
            history.update(self.folder, [EVENT], [DECISION, dict(DECISION, reason="冲突")])
        self.assertEqual(self.resources.read_bytes(), before)
        self.assertFalse(self.events.exists())

    def report(self, name, online, start, fixtures=False):
        path = self.folder / name
        path.mkdir()
        obj = dict(startedAt=start, online=online, entries=2, fixtures=fixtures)
        (path / "summary.json").write_text(json.dumps(obj))
        site = dict(
            id="L01-S001", hash=HASH, at=start, kind="sites", stages={"play": dict(status="OK", frames=3)}
        )
        excluded = dict(site, id="L01-S002", stages={}, excluded="网盘")
        (path / "evidence.jsonl").write_text(json.dumps(site) + "\n" + json.dumps(excluded) + "\n")

    def test_import_only_dated_observations(self):
        self.report("one", True, WHEN)
        self.report("copy", True, WHEN)
        self.report("two", False, "2026-12-26T08:00:00Z")
        self.report("demo-test", True, "2026-12-27T08:00:00Z")
        self.report("stub", False, "2026-12-28T08:00:00Z", True)
        directory = self.folder / "audit"
        legacy = directory / "evidence"
        legacy.mkdir(parents=True)
        (legacy / "android.jsonl").write_text(json.dumps(dict(id="L01-S001", phase="config", hash=HASH)))
        old = dict(id="L01-S001", method="directory", checkedAt=WHEN, status="METADATA_SCHEMA_MATCH")
        (legacy / "interfaces.jsonl").write_text(json.dumps(old))
        (legacy / "selection.json").write_text(json.dumps({"L01-S001": dict(old, hash=HASH)}))
        stats = history.import_history(self.folder, directory)
        self.assertEqual(stats["modes"], {"单纯归类": 2, "离线重放": 1, "联网批次": 2})
        self.assertEqual(stats["batches"], 3)
        self.assertEqual(stats["added"], 5)
        self.assertEqual(history.import_history(self.folder, directory)["added"], 0)
        self.assertFalse((directory / history.TABLE).exists())

    def test_partial_ten_rows_preserves_every_other_identity(self):
        from . import pending
        initial = [dict(DECISION, id=f"S{i:02d}", hash=f"{i:064x}",
                        decision="待适配" if i < 11 else "验收通过") for i in range(12)]
        history.update(self.folder, [], initial)
        queued = [dict.fromkeys(pending.FIELDS, "") | dict(id=r["id"], hash=r["hash"], adapter="App")
                  for r in initial[:11]]
        history._write(self.folder / pending.QUEUE, pending.FIELDS, queued)
        updated = [dict(r, decision="暂缓", reason="验证未通过", checkedAt="2026-12-26T00:00:00Z")
                   for r in initial[:10]]
        events = [dict(EVENT, id=r["id"], hash=r["hash"], batch="ten") for r in updated]
        self.assertEqual(history.update(self.folder, events, updated, partial=True)["added"], 10)
        self.assertEqual(self.read(self.table), updated + initial[10:])
        self.assertEqual(self.read(self.folder / pending.QUEUE), queued[10:])
        self.assertEqual(history.update(self.folder, events, updated, partial=True)["added"], 0)
        before = {p.name: p.read_bytes() for p in self.folder.iterdir() if p.is_file()}
        with self.assertRaisesRegex(ValueError, "指纹"):
            history.update(self.folder, [], [dict(updated[0], hash="f"*64)], partial=True)
        with self.assertRaisesRegex(ValueError, "批次外"):
            history.update(self.folder, [dict(EVENT, id="outside", batch="outside")], updated, partial=True)
        self.assertEqual({p.name: p.read_bytes() for p in self.folder.iterdir() if p.is_file()}, before)
