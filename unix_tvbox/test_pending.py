import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from audit_tools.stage import sha

from . import history, pending
from .http import Failure
from .sources import Source


class HandoffTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)

    def test_only_unresolved_and_exact_ids(self):
        decisions = []
        for n, state in enumerate(("网盘单列", "暂缓", "验收通过", "待适配")):
            row = dict.fromkeys(history.DECISION, "")
            row.update(id=f"S{n}", hash="b" * 64, decision=state)
            decisions.append(row)
        history.update(self.path, [], decisions)
        selected = pending.pending(self.path)
        self.assertEqual(selected, {"S3": "b" * 64})
        wrong = Source("S3", "sites", {}, "c" * 64)
        with patch.object(pending.sources, "load", return_value=([wrong], [])):
            with self.assertRaisesRegex(ValueError, "不一致"):
                pending.replay(self.path, [], selected)
        with self.assertRaisesRegex(ValueError, "过期"):
            pending.summary([], selected)

    def test_extra_cache_cannot_override_rejection(self):
        url = "https://example.org/api"
        key = sha(url.encode())
        data = b"{}"
        for name, status in [("main", "HTTP_403"), ("extras", "OK")]:
            path = self.path / name
            path.mkdir()
            (path / (key + ".json")).write_text(
                json.dumps(dict(size=len(data), status=status, limit=32, sha256=sha(data)))
            )
            (path / (key + ".bin")).write_bytes(data)
        client = pending.Offline([self.path / "main", self.path / "extras"])
        with self.assertRaisesRegex(Failure, "HTTP_403"):
            client.get(url, limit=32)
        client = pending.Offline([self.path, self.path / "extras"])
        self.assertEqual(client.get(url, limit=32), data)
        self.assertFalse(client.online)

    def test_queue_has_no_invented_tests_or_private_fields(self):
        source = Source("S4", "sites", {"type": 3, "api": "csp_Unknown", "ext": "private"}, "a" * 64)
        unhandled = pending.review(source, None, None)
        source.item["api"] = "csp_AppV7"
        alias = pending.review(source, None, None)
        self.assertEqual(alias["action"], "ALIAS_ONLY")
        self.assertNotIn("private", json.dumps(alias))
        self.assertFalse(unhandled["at"])
        events = list(pending.events([unhandled, alias]))
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["mode"], "单纯归类")
        self.assertEqual(history.update(self.path, events, [])["added"], 1)
        self.assertEqual(history.update(self.path, events, [])["added"], 0)
        self.assertFalse((self.path / history.TABLE).exists())

    def test_targeted_replay_preserves_prior_rows_and_records_only_fresh(self):
        def row(sid, h, group, at=""):
            result = dict.fromkeys(pending.FIELDS, "")
            result.update(id=sid, hash=h * 64, adapter=group, at=at)
            return result

        prior = [
            row("S1", "a", "App", "2026-12-25T00:00:00Z"),
            row("S2", "b", "网页", "2026-12-25T00:00:00Z"),
        ]
        chosen = pending.select_rows(prior, {"S1": "a"*64, "S2": "b"*64}, ["S1"], ["App"])
        self.assertEqual(chosen, {"S1": "a"*64})
        fresh = [row("S1", "a", "App", "2026-12-26T00:00:00Z")]
        self.assertEqual(pending.merge_rows(prior, chosen, fresh), [fresh[0], prior[1]])
        self.assertEqual([e["id"] for e in pending.events(fresh)], ["S1"])
        with self.assertRaises(ValueError):
            pending.select_rows(prior, {"S1": "a"*64, "S2": "b"*64}, ["passed"], [])
        with self.assertRaises(ValueError):
            pending.merge_rows(prior, chosen, [row("S1", "c", "App")])
