"""Redacted planning only; no network, plugin, or timestamp updates."""
import json
import tempfile
import unittest
from pathlib import Path

from . import backlog, history, pending


class BacklogTests(unittest.TestCase):
    def test_join_exact_identity_and_do_not_merge_outcomes(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            decisions = []
            rows = []
            evidence = []
            migrations = []
            for i, state in enumerate(("待适配", "待适配", "网盘单列", "验收通过")):
                sid, digest = f"S{i}", str(i) * 64
                decisions.append(dict.fromkeys(history.DECISION, "") | dict(id=sid, hash=digest, decision=state))
                if state != "待适配":
                    continue
                rows.append(dict.fromkeys(pending.FIELDS, "") | dict(id=sid, hash=digest, adapter="App"))
                evidence.append(dict(id=sid, hash=digest, kind="sites", packageHash="a"*64,
                                     route="仅声明代理能力" if i else "待确认"))
                migrations.append({"编号": sid, "包SHA256": "a"*64, "入口类": "csp_Fixture"})
            history._write(path / history.TABLE, history.DECISION, decisions)
            history._write(path / pending.QUEUE, pending.FIELDS, rows)
            ev, mig = path / "evidence.jsonl", path / "migration.csv"
            ev.write_text("\n".join(json.dumps(r) for r in evidence))
            history._write(mig, ("编号", "包SHA256", "入口类"), migrations)
            result = backlog.build(path, ev, mig)
            self.assertEqual([r["route"] for r in result], ["待确认", "仅声明代理能力", "网盘单列", "待确认"])
            self.assertEqual([r["sameImplementationPending"] for r in result], ["2", "2", "", ""])
            self.assertFalse((path / history.HISTORY).exists())
            self.assertEqual(history._read(path / history.TABLE)[1], decisions)
            evidence[1]["hash"] = "f"*64
            ev.write_text("\n".join(json.dumps(r) for r in evidence))
            with self.assertRaisesRegex(ValueError, "身份不一致"):
                backlog.build(path, ev, mig)
