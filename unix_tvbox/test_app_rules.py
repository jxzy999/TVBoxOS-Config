import json
import unittest
from unittest.mock import Mock

from . import app_rules
from .http import Failure
from .sources import Source


def source(ext, api="csp_AppV7"):
    return Source("L01-S001", "sites", {"api": api, "type": 3, "ext": ext}, "test")


class AppRulesTest(unittest.TestCase):
    def test_match_and_classify(self):
        self.assertTrue(app_rules.matches(source({}, "csp_HBgetappCAT")))
        self.assertEqual(app_rules.classify(source("alias")), "ALIAS_ONLY")
        self.assertEqual(app_rules.classify(source(None)), "NO_EXT")
        self.assertIsNone(app_rules.compile_rule(source("https://example.org", "csp_Weather")))
        self.assertIsNone(app_rules.compile_rule(source({"host": "https://a.test", "url": "https://b.test"})))
        self.assertIsNone(app_rules.compile_rule(source("https://pan.baidu.com/")))

    def test_no_secrets_or_unapproved_paths(self):
        ext = {"token": "hidden", "site": "https://example.org/app/a.txt", "ua": "hidden"}
        rule = app_rules.compile_rule(source(ext))
        self.assertEqual(rule["endpoint"], ext["site"])
        self.assertNotIn("hidden", json.dumps(rule))
        for invalid in (
            "http://127.0.0.1",
            "https://a.test/path",
            "https://a.test?u=1",
            "https://a.test:1234",
            "https://a.test/a.js",
            "https://a.test/user/../a.txt",
        ):
            with self.subTest(invalid=invalid):
                self.assertIsNone(app_rules.compile_rule(source(invalid)))

    def test_bootstrap_no_follow(self):
        rule = app_rules.compile_rule(source("config"), {"apiDomain": "https://example.org"})
        for body, status in [
            (b"https://example.com", "BOOTSTRAP_URL"),
            (b'{"domain":"https://example.com","enabled":true}', "BOOTSTRAP_JSON"),
            (b"<html>", "HTML"),
            (b"{", "INVALID_DATA"),
            (b'{"list":[{"vod_id":1,"vod_name":"Test"}]}', "CATALOGUE_ONLY"),
        ]:
            client = Mock(online=False)
            client.get.return_value = body
            stages, urls = app_rules.probe(rule, client, "test")
            self.assertEqual(stages["home"]["status"], status)
            self.assertFalse(urls)
            client.get.assert_called_once_with("https://example.org/", web=True)

    def test_offline_only(self):
        rule = app_rules.compile_rule(source("https://example.org/api.php/v1.vod"))
        with self.assertRaises(ValueError):
            app_rules.probe(rule, Mock(online=True))
        with self.assertRaises(ValueError):
            app_rules.probe(dict(rule, endpoint="http://localhost/"), Mock(online=False))
        client = Mock(online=False)
        client.get.side_effect = Failure("OFFLINE_MISS")
        self.assertEqual(app_rules.probe(rule, client)[0]["home"]["status"], "OFFLINE_MISS")

    def test_explicit_native_cms_full_offline_probe(self):
        from urllib.parse import urlsplit, parse_qs
        api = "https://catalog.example.org/api.php/provide/vod/"
        src = source(api)
        rule = app_rules.compile_rule(src)
        self.assertEqual(rule["family"], "app.cms_cache")
        item = {"vod_id": 42, "vod_name": "自然测试片", "type_name": "纪录片"}
        detail = dict(item, vod_play_from="direct", vod_play_url="第一集$https://catalog.example.org/owned-silent.mp4")
        catalogue = {"list": [item], "class": [{"type_id": "1", "type_name": "纪录片"}]}
        client = Mock(online=False)
        def get(url, **kw):
            self.assertEqual(urlsplit(url).hostname, "catalog.example.org")
            self.assertEqual(urlsplit(url).path, "/api.php/provide/vod/")
            query = parse_qs(urlsplit(url).query)
            body = {"list": [detail]} if "ids" in query else catalogue
            return json.dumps(body).encode()
        client.get.side_effect = get
        stages, urls = app_rules.probe(rule, client, "自然")
        self.assertEqual(stages["home"]["classes"], 1)
        self.assertEqual(stages["search"]["matched"], 1)
        self.assertEqual(stages["detail"]["episodes"], 1)
        self.assertEqual(stages["episode"]["status"], "OK")
        self.assertEqual(stages["resolve"]["status"], "DIRECT_UNVERIFIED")
        self.assertTrue(all(v["offline"] for v in stages.values()))
        self.assertEqual(urls, [])
        self.assertEqual(client.get.call_count, 4)

    def test_explicit_cms_does_not_follow_bootstrap_or_opaque_fields(self):
        api = "https://catalog.example.org/api.php/provide/vod/"
        for ext in ({"url": api, "token": "private"}, {"url": api, "proxy": True}):
            self.assertEqual(app_rules.compile_rule(source(ext))["family"], "app.cache")
        client = Mock(online=False)
        client.get.return_value = b'{"url":"https://another.example.org/api.php/provide/vod/"}'
        rule = app_rules.compile_rule(source(api))
        stages, urls = app_rules.probe(rule, client, "自然")
        self.assertEqual(stages["home"]["status"], "BOOTSTRAP_JSON")
        self.assertEqual(client.get.call_count, 1)
        self.assertFalse(urls)
        with self.assertRaises(ValueError):
            app_rules.probe(dict(rule, endpoint="https://catalog.example.org/"), client)
