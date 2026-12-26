"""Offline DEX migration bookkeeping. Synthetic identities and public counters only."""

import csv
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from . import migration as m


def evidence(i, package="a", **fields):
    data = {
        "id": f"L01-S{i:03d}",
        "kind": "sites",
        "hash": str(i),
        "packageHash": package * 64,
        "adapter": "CMS插件适配",
        "pythonPlugin": "hbcms.Spider",
        "stages": {
            "home": dict(status="OK", count=1),
            "category": dict(status="OK", count=1),
            "search": dict(status="OK", matched=2),
            "detail": dict(status="OK", episodes=5),
            "resolve": dict(status="OK", direct=1),
            "play": dict(status="SKIPPED", frames=0),
        },
    }
    return dict(data, **fields)


def entry(row, api="csp_Demo", **item):
    return (
        row["id"],
        "sites",
        dict(api=api, **item),
        row["hash"],
        {"state": "DEX", "digest": row["packageHash"]},
    )


class MigrationTests(unittest.TestCase):
    def migrate(self, inventory, rows):
        with tempfile.TemporaryDirectory() as tmp, patch.object(m, "inventory", return_value=inventory):
            base = Path(tmp)
            (base / "evidence.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
            stats = m.write(base, base)
            tables = []
            for file in (m.LEDGER, m.QUEUE):
                with (base / file).open(encoding="utf-8-sig", newline="") as f:
                    tables.append(list(csv.DictReader(f)))
            return stats, *tables

    def test_group_by_hash_and_class_never_share_outcomes(self):
        a = evidence(1)
        b = evidence(2, stages={}, jvm={"error": "UnsatisfiedLinkError"})
        c = evidence(3, adapter="JVM隔离", jvm={"error": "ClassNotFoundException"})
        d = evidence(4, "b", adapter="JVM隔离", jvm={"error": "UnsatisfiedLinkError"})
        stats, ledger, queue = self.migrate(
            [entry(a), entry(b), entry(c, "csp_Another"), entry(d)], [a, b, c, d]
        )
        self.assertEqual(stats["phases"], dict.fromkeys(m.PHASES, 1))
        self.assertEqual((stats["groups"], stats["packages"], stats["nativeLinkErrors"]), (3, 2, 2))
        self.assertEqual(stats["decoded"], 0)
        self.assertEqual([r["迁移阶段"] for r in ledger], [m.FULL, m.PARTIAL, m.PENDING, m.NATIVE])
        self.assertEqual(queue[-1]["条目编号"], "L01-S001、L01-S002")

    def test_incomplete_workflow(self):
        for step, extra in (
            ("search", {"matched": 0}),
            ("category", {"offline": True}),
            ("detail", {"episodes": 0}),
            ("resolve", {"direct": 0}),
            ("home", {"status": "CATEGORIES_ONLY"}),
        ):
            row = evidence(1)
            row["stages"][step].update(extra)
            self.assertEqual(m._classify(row)["phase"], m.PARTIAL)

    def test_no_credentials_or_free_text(self):
        raw = "=https://private.example.org/test?key=secret"
        row = evidence(1, name=raw, jvm={"error": raw})
        row["stages"]["search"]["status"] = raw
        other = entry(evidence(2), name="夸克网盘")
        stats, ledger, queue = self.migrate([entry(row, ext=raw), other], [row])
        self.assertEqual(stats["entries"], 1)
        self.assertNotRegex(str([ledger, queue]), r"https|private|secret|网盘")

    def test_mismatched_evidence_rejected(self):
        row = evidence(1)
        for rows in [[], [row, row], [dict(row, hash="old")], [dict(row, packageHash="b" * 64)]]:
            with self.assertRaises(ValueError):
                self.migrate([entry(row)], rows)
        with self.assertRaises(ValueError):
            self.migrate([entry(row, api="csp_bad?key=private")], [row])
