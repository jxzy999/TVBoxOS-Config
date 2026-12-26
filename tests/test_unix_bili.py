import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from audit_tools import unix_bili as bili
from audit_tools import unix_results as ledger


class UnixRules(unittest.TestCase):
    def test_categories_skip_accounts_and_drives(self):
        rows = [
            {"type_id": i, "type_name": n}
            for i, n in [
                ("纪录片", "纪录片"),
                (12, "动漫"),
                (3, "百度网盘"),
                (4, "登录"),
                (False, "测试"),
                (1, "收藏夹"),
                ("cookie", "分类"),
                ("", "空白"),
                ("https://example.org", "外链"),
            ]
        ]
        flags = {
            "纪录片": [
                {"key": "order", "value": [{"v": ""}]},
                {"key": "uid", "value": [{"v": "anything"}]},
            ]
        }
        expected = {"纪录片": {"order"}, "12": set()}
        self.assertEqual(bili.home({"class": rows, "filters": flags}), expected)
        self.assertEqual(bili.home({"classes": rows, "filter": flags}), expected)
        self.assertEqual(bili.home({"class": "ignored"}), {})
        for label in ["a&b", "a", "1", "../", "天" * 16]:
            self.assertIsNone(bili.category(label))
        self.assertTrue(bili.category("纪录片").startswith(bili.HOST + "/all?keyword="))

    @patch.object(bili, "_request")
    def test_respect_robots(self, request):
        request.return_value = (200, {}, b"User-agent: *\nDisallow: /all")
        result = bili.query(["自然", "自然", "纪录片"])
        self.assertEqual(
            result, dict.fromkeys(["自然", "纪录片"], ("POLICY_EXCLUDED", 0))
        )
        request.assert_called_once_with(bili.HOST + "/robots.txt", 8, 512 * 1024)
        request.side_effect = OSError()
        self.assertEqual(bili.query(["自然"]), {"自然": ("POLICY_UNKNOWN", 0)})

    @patch.object(bili, "_request")
    def test_stop_when_redirected(self, request):
        request.side_effect = [(200, {}, b"User-agent: *\nAllow: /"), (302, {}, b"")]
        self.assertEqual(
            [s for s, n in bili.query(["自然", "风光"]).values()],
            ["HTTP_302", "BATCH_STOPPED"],
        )
        self.assertEqual(request.call_count, 2)

    def test_partial_snapshot(self):
        with TemporaryDirectory() as d:
            w = Path(d)
            (w / "upstream").mkdir()
            (w / "packages.json").write_text("[]")
            data = [
                {"api": "csp_test", "type": 3, "name": "movie"},
                {"type": 3, "name": "夸克网盘", "api": "csp_other"},
            ]
            (w / "upstream/01.json").write_text(json.dumps({"sites": data}))
            result = ledger.generate(w, w / "table")
            self.assertEqual(
                (result["total"], result["drive"], result["nonDrive"]), (2, 1, 1)
            )
            self.assertEqual(len(result["missingStages"]), 4)
            self.assertNotIn("网盘", (w / "table/sites.csv").read_text())
            (w / "bili").mkdir()
            (w / "bili/rows.jsonl").write_text(
                json.dumps({"id": "L01-S001", "hash": "stale"})
            )
            with self.assertRaises(ValueError):
                ledger.generate(w, w / "other")

    def test_rule_join(self):
        for row in [
            ledger.portable(None, None, None),
            ledger.portable(
                None,
                {
                    "status": "DETAIL_ONLY",
                    "rows": 2,
                    "detailRows": 1,
                    "episodes": 0,
                    "direct": 0,
                },
                None,
            ),
            ledger.portable({"status": "HOME_CATEGORIES", "groups": 5}, None, None),
            ledger.portable(None, None, {"分级": "仅目录与直链"}),
        ]:
            self.assertEqual(len(row), len(ledger.RULE_HEADERS))
