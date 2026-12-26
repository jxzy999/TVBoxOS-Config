"""Replay plans, explicit proxy links and cache failures, with no external services."""

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from . import bili, channels, hbcms, plans, proxy
from .http import Client, Failure
from .sources import Source
from .test_hbcms import BASE, SITE, rows


class RouteTests(unittest.TestCase):
    def test_explicit_search_unavailable(self):
        get = Mock(side_effect=[rows(BASE), "暂不支持搜索".encode(), rows(BASE)])
        stages, _ = hbcms.probe(SITE, get, "自然")
        self.assertEqual(stages["search"]["status"], "SEARCH_UNSUPPORTED")
        self.assertEqual(stages["detail"]["status"], "OK")

    def test_proxy_episode_is_evidence_never_requested(self):
        item = dict(BASE, vod_play_from="web", vod_play_url="一$http://127.0.0.1:9978/proxy?do=m3u8")
        get = Mock(side_effect=[rows(BASE), rows(BASE), rows(item)])
        stages, links = hbcms.probe(SITE, get, "自然")
        self.assertEqual(links, [])
        self.assertEqual(stages["resolve"]["status"], "PROXY_REQUIRED")
        self.assertEqual(proxy.inspect(SITE, links, row={"stages": stages})["status"], "必须代理")
        self.assertEqual(get.call_count, 3)

    def test_live_proxy_requires_no_network(self):
        site = {"channels": [{"name": "电视", "url": "proxy://go=live"}]}
        _, urls, records = channels.probe("L01-L001", site, "", Mock(side_effect=AssertionError))
        self.assertFalse(urls)
        self.assertEqual(records[0]["route"], "必须代理")

    def test_bili_never_promotes_public_web_pages(self):
        get = Mock(return_value=b'<a href="/video/BV0123456789/">')
        stages, urls = bili.probe({}, {"class": [{"type_id": "自然", "type_name": "自然"}]}, get, "自然")
        self.assertEqual(stages["search"]["status"], "IDS_ONLY")
        self.assertEqual(stages["resolve"]["status"], "NEEDS_PARSE")
        self.assertEqual(urls, [])

    def test_replay_rejects_changed_site_and_does_not_import_user_code(self):
        site = Source("L01-S001", "sites", {}, "hash")
        with tempfile.TemporaryDirectory() as tmp:
            plan = Path(tmp) / "plan.json"
            args = SimpleNamespace(entry=[], jvm=None, python_plan=plan)
            entry = {"id": site.id, "hash": site.digest, "plugin": "hbcms.Spider"}
            plan.write_text(json.dumps([entry]))
            self.assertEqual(plans.select([site], args), [site])
            for edit in [{"plugin": "other.Spider"}, {"hash": "old"}]:
                plan.write_text(json.dumps([dict(entry, **edit)]))
                with self.assertRaises(ValueError):
                    plans.select([site], args)

    def test_missing_cache_body_not_retried(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            transport = Mock(return_value=(200, {}, b"ok"))
            client = Client(cache, online=True, dns=Mock(), transport=transport)
            client.get("https://example.org/demo")
            next(cache.glob("*.bin")).unlink()
            with self.assertRaisesRegex(Failure, "CACHE_CHANGED"):
                client.get("https://example.org/demo")
            self.assertEqual(transport.call_count, 1)
