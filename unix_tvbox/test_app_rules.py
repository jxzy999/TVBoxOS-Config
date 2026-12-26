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
