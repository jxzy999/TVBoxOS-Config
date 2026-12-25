"""TVBox import and permission checks use in-memory documents only."""

import json
import unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from discovery.network import Client
from discovery.upstream import collect, filter_record


HOST = "https://source.example"
MIRROR = "https://mirror.example"
CDN = "https://media.example"
OTHER = "https://other.example"
ROOT = HOST + "/tv/duo.json"
LEAF = {"sites": [{"key": "one", "name": "点播", "type": 1, "api": "./api"}]}
NOW = 1_800_000_000


class UpstreamTests(unittest.TestCase):
    def setUp(self):
        self.settings = SimpleNamespace(upstreams=[ROOT], max_configs=20, max_depth=3, allow_plugins=False)
        self.client = Client([HOST, MIRROR, CDN], delay=0)
        self.docs = {}
        self.redirects = {}
        self.obs = {}
        self.client.get = Mock(side_effect=self.get)
        self.client.probe = Mock(side_effect=AssertionError("No media checks during config parsing"))
        clock = patch("discovery.upstream.time.time", return_value=NOW)
        clock.start()
        self.addCleanup(clock.stop)

    def get(self, url):
        body = self.docs[url]
        if isinstance(body, Exception):
            raise body
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        return body, self.redirects.get(url, url), "application/json"

    def collect(self, doc):
        self.docs[ROOT] = doc
        return collect(self.settings, self.client, self.obs)

    def test_nested_indices_cycles_dedup_and_redirects(self):
        index = MIRROR + "/all/config.json"
        child = MIRROR + "/one"
        final = CDN + "/sources/api.json"
        self.docs[index] = {"urls": [ROOT, {"api": "../one", "name": "线路一"}, "/one#duplicate"]}
        self.docs[child] = LEAF
        self.redirects[child] = final
        records = self.collect({"storeHouse": [{"sourceName": "仓", "sourceUrl": index}]})
        self.assertEqual(self.client.get.call_args_list, [call(ROOT), call(index), call(child)])
        self.assertEqual(records, [{
            "root": ROOT, "chain": [index, child], "entry": child, "url": final, "checked": NOW, "name": "线路一",
            "config": {"sites": [dict(LEAF["sites"][0], api=CDN + "/sources/api")],
                       "lives": [], "parses": []},
        }])
        self.assertEqual(self.obs, {ROOT: "config-index", index: "config-index", child: "config-ok"})
        self.assertIsNone(filter_record(records[0], Client([HOST, CDN]), False))
        self.assertIsNone(filter_record(records[0], Client([MIRROR, CDN]), False))
        self.assertIsNone(filter_record(records[0], Client([HOST, MIRROR]), False))

    def test_redirected_index_authority_rechecked(self):
        self.redirects[ROOT] = MIRROR + "/index"
        self.docs[CDN + "/config"] = LEAF
        records = self.collect({"urls": [CDN + "/config"]})
        self.assertEqual(records[0]["chain"], [MIRROR + "/index"])
        self.assertIsNone(filter_record(records[0], Client([HOST, CDN]), False))

    def test_root_spelling_preserved_and_same_final_url_published_once(self):
        self.settings.upstreams = [ROOT + "#label", ROOT, MIRROR + "/alias", CDN + "/cfg"]
        self.redirects[ROOT] = self.redirects[MIRROR + "/alias"] = CDN + "/cfg"
        self.docs[MIRROR + "/alias"] = LEAF
        records = self.collect(LEAF)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["root"], ROOT + "#label")
        self.assertEqual(filter_record(records[0], self.client, False), records[0])
        self.assertEqual(self.client.get.call_args_list, [call(ROOT), call(MIRROR + "/alias")])

    def test_jsonc_and_allowed_fields_only(self):
        content = r'''// import
        { "sites": [
          /* comment */ {"type":"1", "key":"主站", "name":"a,] b,} // \" /* c */",
            "api":"../api?fmt=json", "searchable":"1","categories":["电影","体育",],
            "click":"untrusted", "script":"untrusted", "header":{"Cookie":"secret"},},
          {"type":4,"key":"api","api":"//media.example/api","ext":"./data.json"},],
          "flags":["abc","xyz","abc",],
          "parses":[{"name":"选项", "type":1, "url":"./parse?url=",
                     "ext":{"flag":["abc"],"header":{"X":"no"}}},],
          "rules":[{"script":"untrusted"}],"doh":[],"hosts":["bad"],"proxy":"bad","ijk":[],
          "spider":"./ignored.jar", /* tail */
        }'''
        row, = self.collect(content.encode("utf-8-sig"))
        self.assertEqual(row["config"], {
            "sites": [
                dict(type=1, key="主站", name='a,] b,} // " /* c */', api=HOST + "/api?fmt=json",
                     searchable=1, categories=["电影", "体育"]),
                dict(type=4, key="api", name="api", api=CDN + "/api", ext=HOST + "/tv/data.json"),
            ],
            "lives": [], "flags": ["abc", "xyz"],
            "parses": [dict(name="选项", type=1, url=HOST + "/tv/parse?url=", ext={"flag": ["abc"]})],
        })

    def test_direct_live_only_and_optional_guide(self):
        row, = self.collect({"lives": [
            {"name": "电视", "api": "./live.txt", "epg": OTHER + "/guide.xml", "ua": "TVBox/1"},
            {"name": "坏", "url": "proxy://do=live"}, {"name": "提示", "url": "切换成你自己的地址"},
            {"name": "缺", "type": 0}, {"name": "坏", "url": OTHER + "/not-allowed.m3u"},
        ]})
        self.assertEqual(row["config"], {"sites": [], "parses": [], "lives": [
            dict(type=0, name="电视", url=HOST + "/tv/live.txt", ua="TVBox/1")
        ]})
        self.assertEqual(self.obs[OTHER + "/guide.xml"], "config-review")
        self.assertEqual(self.obs[OTHER + "/not-allowed.m3u"], "config-review")

    def test_plugins_require_opt_in_and_are_never_fetched(self):
        doc = {"spider": "../spider.jar;md5;" + "a" * 32, "sites": [
            {"type": 3, "key": "csp", "api": "csp_Example", "ext": "./details.json"},
            {"type": 3, "key": "own", "api": "csp_Custom", "jar": CDN + "/mine.jar;md5;./checksum"},
            {"type": 3, "key": "js", "api": "./player.js?k=1", "ext": {"url": "//media.example/data"}},
            {"type": 3, "key": "py", "api": "./player.py"},
            {"type": 3, "key": "bad", "api": OTHER + "/load.py"},
            {"type": 3, "key": "bad-ext", "api": "csp_Bad", "ext": {"url": OTHER + "/bad"}},
            {"type": 3, "key": "bad-jar", "api": "csp_Bad", "jar": "./a.jar;md5;" + OTHER + "/md5"},
            {"type": 3, "key": "bad-script", "api": "./player.js", "ext": {"script": "code"}},
        ], "lives": [{"name": "直播", "type": 3, "api": "csp_Channel"}]}
        self.assertEqual(self.collect(doc), [])
        self.assertEqual(self.obs[ROOT], "config-filtered")
        self.settings.allow_plugins = True
        row, = self.collect(doc)
        config = row["config"]
        self.assertNotIn("spider", config)
        self.assertEqual([s["key"] for s in config["sites"]], ["csp", "own", "js", "py"])
        csp, own, js, py = config["sites"]
        self.assertEqual(csp["jar"], HOST + "/spider.jar;md5;" + "a" * 32)
        self.assertEqual(csp["ext"], HOST + "/tv/details.json")
        self.assertEqual(config["lives"][0]["jar"], csp["jar"])
        self.assertEqual(own["jar"], CDN + "/mine.jar;md5;" + HOST + "/tv/checksum")
        self.assertEqual(js["api"], HOST + "/tv/player.js?k=1")
        self.assertEqual(js["ext"], {"url": CDN + "/data"})
        self.assertEqual(py["api"], HOST + "/tv/player.py")
        self.assertEqual(self.client.get.call_args_list, [call(ROOT), call(ROOT)])
        self.assertIsNone(filter_record(row, self.client, False))
        filtered = filter_record(row, Client([HOST]), True)
        self.assertEqual(filtered["config"]["sites"], [csp, py])
        self.assertEqual(filter_record(row, self.client, True), row)

    def test_invalid_fields_and_unauthorized_urls(self):
        valid = LEAF["sites"][0]
        invalid = [None, {}, dict(valid, type=True), dict(valid, type="unknown"), dict(valid, key=[]),
                   dict(valid, ext=12), dict(valid, playUrl=OTHER + "/play"), dict(valid, searchable=2),
                   dict(valid, categories="bad"), dict(valid, jar="./a.jar"), dict(valid, type=3, api="csp_Test")]
        for bad in ["javascript:alert(1)", "file:///tmp/a", "https://x@source.example/a", "https://[broken",
                    "csp_Test", "./a.js?test=1", "./a.p%79", "./a.jar", "bad\nURL", "proxy://foo", OTHER]:
            invalid.append(dict(valid, api=bad))
        record, = self.collect({"sites": [valid, *invalid], "parses": [
            {"type": 1, "url": "./api", "name": "parse", "ext": "x"},
            {"type": 3, "url": "./api", "name": "plugin"},
            {"type": 0, "url": OTHER, "name": "blocked"}]})
        self.assertEqual(len(record["config"]["sites"]), 1)
        self.assertFalse(record["config"]["parses"])
        self.assertEqual(self.obs[OTHER], "config-review")

    def test_cached_record_revalidation_ignores_unknown_fields_and_never_mutates(self):
        record, = self.collect(dict(LEAF, lives=[{"name": "外部", "url": CDN + "/live.txt"}]))
        record["config"]["hosts"] = ["override"]
        before = deepcopy(record)
        filtered = filter_record(record, Client([HOST]), False)
        self.assertEqual(filtered["config"]["lives"], [])
        self.assertNotIn("hosts", filtered["config"])
        self.assertEqual(record, before)
        for bad in [None, {}, dict(record, chain={}), dict(record, checked=True), dict(record, config=[])]:
            self.assertIsNone(filter_record(bad, self.client, False))

    def test_failures_and_limits_are_isolated(self):
        self.settings.max_configs = 4
        self.settings.max_depth = 1
        self.docs.update({HOST + "/a": OSError("offline"), HOST + "/b": {"urls": ["/too-deep"]},
                          HOST + "/c": LEAF})
        self.assertEqual(len(self.collect({"urls": [OTHER, "/a", "/b", "/c", "/d"]})), 1)
        self.assertEqual(self.client.get.call_count, 4)
        self.assertEqual(self.obs[HOST + "/a"], "config-unavailable")
        self.assertEqual(self.obs[HOST + "/too-deep"], "config-depth")
        self.assertEqual(self.obs[HOST + "/d"], "config-deferred")
        self.assertEqual(self.obs[OTHER], "config-review")

    def test_never_queue_plugin_or_accept_external_redirect(self):
        self.settings.allow_plugins = True
        self.docs[HOST + "/alias"] = LEAF
        self.redirects[HOST + "/alias"] = OTHER + "/config"
        self.assertFalse(self.collect({"urls": ["./a.js", "./s.py", "./spider.jar", "/alias"]}))
        self.assertEqual(self.client.get.call_args_list, [call(ROOT), call(HOST + "/alias")])
        self.assertEqual(self.obs[OTHER + "/config"], "config-review")

    def test_malformed_and_unsupported_documents_have_status(self):
        for content in [b"document", b"{/*x}", b'{ "bad": "unterminated }', b"[" * 2000, b"\xff",
                        {"sites": {}}, {"urls": "bad"}, {"parses": []}, {"unknown": 1}, []]:
            with self.subTest(content=str(content)[:30]):
                self.assertEqual(self.collect(content), [])
                self.assertIn(self.obs[ROOT], ("config-invalid", "config-unsupported", "config-filtered"))
