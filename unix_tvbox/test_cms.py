"""Offline protocol tests. No DNS, credentials, applications, or saved catalogues."""

import json
import unittest
from urllib.parse import parse_qs, quote_plus, urlsplit

from unix_tvbox.cms import probe, supports

API = "https://cms.example.org/api.php/provide/vod/"
HLS = "https://cdn.example.org/watch/index.m3u8"
PAGE = "https://web.example.org/title/42"
ITEM = dict(vod_id=42, vod_name="检索词测试片名", type_name="纪录片")
CLASSES = [{"type_id": i, "type_name": x} for i, x in enumerate(["音乐", "电影", "纪录片"])]


def body(*items, classes=None):
    return json.dumps({"list": items, "class": classes or []}).encode()


class PlaybackTests(unittest.TestCase):
    def run_probe(self, site, responses, keyword="检索词"):
        requests = []

        def fetch(url):
            parsed = urlsplit(url)
            requests.append((parsed.hostname, parsed.path, parse_qs(parsed.query)))
            result = responses[len(requests) - 1]
            if isinstance(result, Exception):
                raise result
            return result

        stages, links = probe(site, fetch, keyword)
        self.assertEqual(len(requests), len(responses))
        self.assertEqual(set(stages), {"home", "category", "search", "detail", "resolve"})
        for stage in stages.values():
            self.assertRegex(stage["status"], "^[A-Z0-9_]+$")
            if "initialStatus" in stage:
                self.assertEqual(stage["initialStatus"], "EMPTY")
            self.assertTrue(
                all(type(v) is int for k, v in stage.items() if k not in {"status", "initialStatus"})
            )
        for host, path, _ in requests:
            self.assertEqual((host, path), ("cms.example.org", "/api.php/provide/vod/"))
        return stages, links, [q for _, _, q in requests]

    def test_json_directory_and_distinct_play_lines(self):
        site = dict(type=1, api=API + "?ac=list&lang=zh", categories=["纪录片"])
        detail = dict(ITEM, vod_play_from="web$$$hls", vod_play_url=f"1${PAGE}#2${PAGE}/2$$$1${HLS}#2${HLS}")
        stages, links, q = self.run_probe(site, [body(classes=CLASSES), body(ITEM), body(ITEM), body(detail)])
        self.assertEqual(links, [PAGE, HLS])
        self.assertTrue(all(x["status"] == "OK" for x in stages.values()))
        self.assertEqual(stages["search"]["matched"], 1)
        self.assertEqual(stages["home"]["classes"], 2)
        self.assertEqual(stages["detail"]["episodes"], 4)
        self.assertEqual(stages["resolve"]["direct"], 1)
        self.assertEqual(q[0], {"ac": ["list"], "lang": ["zh"]})
        self.assertEqual(q[1], {"ac": ["detail"], "lang": ["zh"], "t": ["2"], "pg": ["1"]})
        self.assertEqual(q[2], {"ac": ["detail"], "lang": ["zh"], "wd": ["检索词"]})
        self.assertEqual(q[3], {"ac": ["detail"], "lang": ["zh"], "ids": ["42"]})

    def test_search_only_uses_titles_that_contain_keyword(self):
        site = dict(type=1, api=API)
        match = dict(ITEM, vod_id=50, vod_name="地球 Nature 自然")
        unrelated = dict(ITEM, vod_id=11, vod_name="其他影片", vod_content="Nature")
        s, _, q = self.run_probe(site, [body(), body(unrelated, match), body(match)], keyword="ＮＡＴＵＲＥ")
        self.assertEqual(s["search"]["status"], "OK")
        self.assertEqual((s["search"]["matched"], s["search"]["count"]), (1, 2))
        self.assertEqual(q[-1]["ids"], ["50"])
        for rows, status in (([unrelated], "NO_MATCH"), ([], "EMPTY")):
            with self.subTest(status=status):
                s, links, _ = self.run_probe(site, [body(), body(*rows)], keyword="Nature")
                self.assertEqual(s["search"]["status"], status)
                self.assertEqual(s["search"]["matched"], 0)
                self.assertEqual(s["search"]["count"], len(rows))
                self.assertEqual(s["detail"]["status"], "NO_ID")
                self.assertFalse(links)

    def test_empty_parent_tries_one_named_safe_descendant(self):
        classes = [
            dict(type_id=i, type_pid=p, type_name=n)
            for i, p, n in (
                (1, 0, "电影"),
                (2, 0, "综艺"),
                (3, 2, "访谈"),
                (4, 1, "音乐"),
                (5, 1, "夸克网盘"),
                (6, 1, "剧情"),
                (7, "6", "动作片"),
                (8, 6, "动画片"),
            )
        ]
        for child, expected in ((body(ITEM), "OK"), (body(), "EMPTY")):
            with self.subTest(status=expected):
                results = [body(classes=classes), body(), child]
                if expected == "OK":
                    results.append(body(ITEM))
                s, _, q = self.run_probe(dict(type=1, api=API, searchable=0), results)
                self.assertEqual([r["t"] for r in q if "t" in r], [["1"], ["7"]])
                category = s["category"]
                self.assertEqual((category["attempts"], category["status"]), (2, expected))
                self.assertEqual((category["initialStatus"], category["initialCount"]), ("EMPTY", 0))
                self.assertGreaterEqual(category["ms"], category["initialMs"])

    def test_no_fallback_for_denied_unrelated_or_cyclic_classes(self):
        site = dict(type=1, api=API, searchable=0)
        denied = OSError("do not retry")
        denied.status = "HTTP_403"
        for parents, response, status in (
            ([0, 1], denied, "HTTP_403"),
            ([0, 0], body(), "EMPTY"),
            ([2, 1], body(), "EMPTY"),
            ([0, 1], b"bad data", "INVALID_DATA"),
        ):
            with self.subTest(parents=parents, status=status):
                classes = [
                    dict(type_id=i, type_name="电影" + str(i), type_pid=pid)
                    for i, pid in enumerate(parents, 1)
                ]
                s, _, _ = self.run_probe(site, [body(classes=classes), response])
                self.assertEqual(s["category"]["status"], status)
                self.assertNotIn("initialStatus", s["category"])

    def test_xml_class_cdata_and_videolist(self):
        row = "<id>2</id><name><![CDATA[例子 & 测试]]></name><type>电影</type>"

        def xml(episodes=""):
            return (
                f'<rss><class><ty id="5">电影</ty></class><list><video>{row}'
                f'<dl><dd flag="m3u8"><![CDATA[{episodes}]]></dd></dl>'
                "</video></list></rss>"
            ).encode()

        stages, links, q = self.run_probe(dict(type=0, api=API), [xml(), xml(), xml(), xml("正片$" + HLS)])
        self.assertEqual(links, [HLS])
        self.assertEqual(stages["detail"]["episodes"], 1)
        self.assertEqual(stages["search"]["status"], "NO_MATCH")
        self.assertEqual(stages["search"]["matched"], 0)
        self.assertEqual(q[1], dict(ac=["videolist"], t=["5"], pg=["1"]))
        self.assertEqual(q[2], dict(wd=["检索词"]))
        self.assertEqual(q[3], dict(ac=["videolist"], ids=["2"]))

    def test_xml_explicit_child_category(self):
        root = '<rss><class><ty id="1">电影</ty><ty id="9" pid="1">科幻片</ty></class></rss>'
        empty = b"<rss><list/></rss>"
        s, _, q = self.run_probe(dict(type=0, api=API, searchable=0), [root.encode(), empty, empty])
        self.assertEqual(q[2], dict(ac=["videolist"], t=["9"], pg=["1"]))
        self.assertEqual(s["category"]["initialStatus"], "EMPTY")

    def test_type4_server_resolves_episode(self):
        site = dict(type=4, api=API + "?type=public", ext="{}")
        detail = dict(ITEM, vod_play_from="f", vod_play_url="第一集$ep42#第二集$ep43")
        stages, links, q = self.run_probe(
            site,
            [
                body(classes=CLASSES),
                body(),
                body(ITEM),
                body(detail),
                json.dumps({"url": HLS, "parse": 0}).encode(),
            ],
        )
        self.assertTrue(all(x["extend"] == ["{}"] and x["type"] == ["public"] for x in q))
        self.assertEqual(q[0]["filter"], ["true"])
        self.assertEqual(q[1]["ext"], ["e30="])
        self.assertEqual(q[2]["quick"], ["false"])
        self.assertEqual(q[2]["wd"], [quote_plus("检索词")])
        self.assertEqual(q[3]["ids"], ["42"])
        self.assertEqual(q[4]["play"], ["ep42"])
        self.assertEqual(q[4]["flag"], ["f"])
        self.assertEqual(stages["resolve"]["status"], "OK")
        self.assertEqual(links, [HLS])

    def test_type4_nested_parse_and_headers(self):
        detail = dict(ITEM, vod_play_from="line", vod_play_url="1$ep42")
        for result, expected, status in (
            (dict(url=PAGE, parse=1), [PAGE], "NEEDS_PARSE"),
            (dict(url=HLS, header={"Authorization": "private"}), [], "EMPTY"),
            (dict(url=HLS + "?token=private"), [], "EMPTY"),
            (dict(url="http://127.0.0.1/proxy"), [], "EMPTY"),
        ):
            with self.subTest(status=status):
                stages, urls, _ = self.run_probe(
                    dict(type=4, api=API, searchable=0),
                    [body(ITEM), body(detail), json.dumps(result).encode()],
                )
                self.assertEqual(urls, expected)
                self.assertEqual(stages["resolve"]["status"], status)
                self.assertEqual(stages["resolve"]["direct"], 0)

    def test_only_standard_hb_endpoint_no_plugin(self):
        site = dict(type=3, api="csp_HBcms10CAT", ext=API, searchable=0)
        self.assertTrue(supports(site))
        detail = dict(ITEM, vod_play_from="line", vod_play_url=HLS)
        stages, urls, q = self.run_probe(site, [body(ITEM), body(detail)])
        self.assertEqual(q, [{}, {"ac": ["detail"], "ids": ["42"]}])
        self.assertEqual(stages["search"]["status"], "DISABLED")
        self.assertEqual(urls, [HLS])
        for url in (API + "?key=secret", API + "config.js", "file:///a", API + "?type=priv"):
            self.assertFalse(supports(dict(site, ext=url)))
        self.assertFalse(supports(dict(site, api="csp_Unknown")))

    def test_excluded_inputs_never_sent(self):
        for site in (
            dict(type=True, api=API),
            dict(type=1, api=API + "?token=secret"),
            dict(type=1, api=API, name="夸克网盘"),
            dict(type=1, api=API, name="音乐"),
            dict(type=4, api=API, ext={"cookie": "private"}),
            dict(type=4, api=API, ext=API),
            dict(type=1, api=API, header={"Cookie": "x"}),
        ):
            with self.subTest(kind=site["type"]):
                self.assertFalse(supports(site))
                self.run_probe(site, [])

    def test_filter_episodes_and_reject_mismatch(self):
        detail = dict(
            ITEM,
            vod_play_from="line",
            vod_play_url="#".join(
                ["歌曲$" + HLS, "https://pan.quark.cn/s/1", HLS + "?auth=1", "http://127.0.0.1/", HLS]
            ),
        )
        site = dict(type=1, api=API, searchable=0)
        stages, links, _ = self.run_probe(site, [body(ITEM), body(detail)])
        self.assertEqual(stages["detail"]["episodes"], 1)
        self.assertEqual(links, [HLS])
        for wrong in (dict(detail, vod_id=25), dict(detail, vod_name="错误片名")):
            stages, links, _ = self.run_probe(site, [body(ITEM), body(wrong)])
            self.assertEqual(stages["detail"]["status"], "DETAIL_MISMATCH")
            self.assertFalse(links)

    def test_denied_and_malformed(self):
        denied = RuntimeError("private response text")
        denied.status = "HTTP_403"
        stages, links, _ = self.run_probe(dict(type=1, api=API), [denied])
        self.assertEqual(stages["home"]["status"], "HTTP_403")
        self.assertEqual(stages["search"]["status"], "SKIPPED")
        self.assertFalse(links)
        for kind, bad in [(1, b"{}"), (0, b"<!DOCTYPE rss><rss><list/></rss>"), (1, b"<html>invalid</html>")]:
            stages, _, _ = self.run_probe(dict(type=kind, api=API, searchable=0), [bad])
            self.assertEqual(stages["home"]["status"], "INVALID_DATA")


if __name__ == "__main__":
    unittest.main()
