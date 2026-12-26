import json
import unittest
from unittest.mock import Mock

from unix_tvbox.bili_rules import compile_rule, probe
from unix_tvbox.http import Failure
from unix_tvbox.sources import Source


class BiliRulesTests(unittest.TestCase):
    def setUp(self):
        self.source = Source("one", "sites", {"type": 3, "api": "csp_BiliGuard"}, "a")
        self.data = {
            "classes": [
                {"type_id": "教育", "type_name": "课堂"},
                {"type_id": "授权", "type_name": "需要登录"},
                {"type_id": "网盘", "type_name": "网盘"},
            ],
            "filter": {
                "教育": [
                    {"key": "order", "value": [{"n": "热门", "v": "click"}, {"n": "bad", "v": "https://x"}]},
                    {"key": "cookie", "value": [{"n": "x", "v": "private"}]},
                ]
            },
            "cookie": "private",
        }

    def test_public_data_only(self):
        rule = compile_rule(self.source, self.data)
        self.assertEqual(rule["class"], [self.data["classes"][0]])
        self.assertEqual(rule["filters"]["教育"][0]["value"], [{"n": "热门", "v": "click"}])
        self.assertNotIn("private", json.dumps(rule))
        self.assertNotIn("cookie", json.dumps(rule))
        self.assertIsNone(compile_rule(self.source, {}))
        self.source.item["api"] = "csp_BiliveAmns"
        self.assertIsNone(compile_rule(self.source, self.data))

    def test_search_is_scoped_and_does_not_imply_playback(self):
        client = Mock()
        client.scoped.return_value.return_value = b'<a href="/video/BV1234567890">'
        stages, urls = probe(compile_rule(self.source, self.data), client, "自然")
        client.scoped.assert_called_once_with({"https://search.bilibili.com"}, web=True)
        self.assertEqual(stages["home"]["filters"], 1)
        self.assertEqual(stages["category"]["status"], "IDS_ONLY")
        self.assertEqual(stages["resolve"]["status"], "NEEDS_PARSE")
        self.assertEqual(urls, [])

    def test_disabled_and_policy(self):
        self.source.item["searchable"] = 0
        client = Mock()
        client.scoped.return_value.side_effect = Failure("ROBOTS_DENIED")
        stages, urls = probe(compile_rule(self.source, self.data), client, "自然")
        self.assertEqual(stages["search"]["status"], "DISABLED")
        self.assertEqual(stages["category"]["status"], "ROBOTS_DENIED")
        self.assertEqual(urls, [])
        with self.assertRaises(Failure):
            probe({"version": 2}, client, "自然")

    def test_no_music_requests(self):
        rule = compile_rule(self.source, {"class": [{"type_id": "歌曲", "type_name": "歌曲"}]})
        client = Mock()
        stages, urls = probe(rule, client, "歌曲")
        client.scoped.return_value.assert_not_called()
        self.assertEqual(stages["home"]["classes"], 1)
        self.assertEqual(urls, [])
