import unittest
from copy import deepcopy

from discovery.merge import merge_config
from discovery.server import config


BASE = "https://tv.example"
EMPTY = {"sites": [], "lives": [], "parses": []}


def line(name="线路", **sections):
    return {"root": BASE + "/root", "url": BASE + "/child", "name": name, "checked": 123,
            "config": {**EMPTY, **sections}}


class MergeTests(unittest.TestCase):
    def test_local_library_wins_and_inputs_are_independent(self):
        local = config(BASE, [{"source": BASE + "/home"}])
        duplicate = {"key": "copy", "name": "镜像", "type": "1", "api": BASE + "/api/all"}
        collision = dict(local["sites"][0], api=BASE + "/other", ext={"tags": ["one"]})
        records = [line("备选", sites=[duplicate, collision], spider="ignored", urls=["ignored"])]
        before = deepcopy((local, records))
        result = merge_config(local, records)
        self.assertEqual(set(result), {"sites", "parses", "lives"})
        first, second = result["sites"]
        self.assertEqual(first, local["sites"][0])
        self.assertEqual(second["api"], collision["api"])
        self.assertNotEqual(first["name"], second["name"])
        self.assertNotEqual(first["key"], second["key"])
        self.assertEqual(merge_config(local, [dict(records[0], checked=999)]), result)
        first["key"] = "changed"
        second["ext"]["tags"].clear()
        self.assertEqual((local, records), before)

    def test_site_dependencies_and_repeated_line_names(self):
        plugin = {"type": 3, "api": "csp_Demo", "key": "py_demo", "name": "教程",
                  "jar": BASE + "/one.jar", "ext": {"lang": "zh", "section": 2}}
        duplicate = dict(plugin, key="alias", name="教程副本", ext={"section": 2, "lang": "zh"})
        variants = [plugin, dict(plugin, jar=BASE + "/two.jar"), dict(plugin, ext={"lang": "en"}),
                    dict(plugin, playUrl=BASE + "/play?url=")]
        records = [line(sites=[item]) for item in variants + [duplicate]]
        sites = merge_config(EMPTY, records)["sites"]
        self.assertEqual(len(sites), len(variants))
        self.assertEqual(len({site["key"] for site in sites}), len(variants))
        self.assertEqual(len({site["name"] for site in sites}), len(variants))
        for site, expected in zip(sites, variants):
            self.assertTrue(site["key"].startswith("py_"))
            self.assertEqual(dict(site, key=plugin["key"], name=plugin["name"]), expected)

    def test_grouped_library_and_distinct_endpoint_types(self):
        local = config(BASE, [{"source": "https://b.example/a"}, {"source": "https://a.example/b"}], True)
        site = {"type": 1, "key": "feed", "api": BASE + "/feed?token=one"}
        records = [line(sites=[site, dict(site, type=0), dict(site, api=BASE + "/feed?token=two")])]
        sites = merge_config(local, records)["sites"]
        self.assertEqual(sites[:2], local["sites"])
        self.assertEqual([s["type"] for s in sites[2:]], [1, 0, 1])
        self.assertEqual(len({s["name"] for s in sites}), len(sites))

    def test_live_url_alias_headers_and_epg(self):
        playlist = {"name": "直播", "url": BASE + "/live.m3u", "ua": "TVBox"}
        duplicate = {"name": "副本", "type": 0, "api": playlist["url"], "header": {"User-Agent": "TVBox"}}
        variants = [playlist, dict(playlist, ua="Other"), dict(playlist, epg=BASE + "/guide")]
        result = merge_config(EMPTY, [line(lives=[playlist, duplicate]), line(lives=variants[1:])])
        self.assertEqual(result["sites"], [])
        self.assertEqual(len({s["name"] for s in result["lives"]}), len(variants))
        self.assertEqual([dict(s, name="直播") for s in result["lives"]], variants)

    def test_parse_flags_and_android_builtin_name(self):
        parser = {"name": "超级解析", "url": BASE + "/parse?url=", "ext": {"flag": ["b", "a"]}}
        same = dict(parser, name="另一个名称", type=0, ext={"flag": ["a", "b"]})
        other = dict(parser, ext={"flag": ["c"]})
        records = [line(parses=[parser], flags=["a", "b"], lives=[{"url": BASE + "/live"}]),
                   line(parses=[same, other], flags=["b", "c"])]
        merged = merge_config(EMPTY, records)
        first, second = merged["parses"]
        self.assertEqual(merged["flags"], ["a", "b", "c"])
        self.assertEqual(first["ext"], parser["ext"])
        self.assertEqual(second["ext"], other["ext"])
        self.assertEqual(len({"超级解析", first["name"], second["name"]}), 3)

    def test_no_usable_sources_does_not_invent_a_site(self):
        self.assertEqual(merge_config(EMPTY, []), EMPTY)
