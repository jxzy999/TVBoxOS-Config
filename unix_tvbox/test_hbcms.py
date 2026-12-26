"""Offline Spider tests with generated CMS data, never third-party code or media."""

import json
import unittest
from unittest.mock import Mock, patch

from unix_tvbox import cms, demo
from unix_tvbox.hbcms import MAX_BYTES, Spider, probe
from unix_tvbox.http import Failure

API = demo.ROOT + "api.php/provide/vod/"
SITE = {"type": 3, "api": "csp_HBcms10CAT", "ext": API}
BASE = {"vod_id": 42, "vod_name": "自然测试", "type_name": "纪录片"}


def rows(*items):
    return json.dumps({"list": items}).encode()


def fixture():
    replies = demo._catalogue(1, API)
    spider = Spider(Mock(side_effect=replies.__getitem__))
    spider.init(API)
    return spider, replies


class ProbeParityTests(unittest.TestCase):
    def check_parity(self, site, responses, keyword="自然"):
        def run(fn):
            fetch = Mock(
                side_effect=responses.__getitem__ if isinstance(responses, dict) else iter(responses)
            )
            stages, links = fn(site, fetch, keyword)
            for stage in stages.values():
                stage.pop("ms", None)
                stage.pop("initialMs", None)
            return stages, links, fetch.call_args_list

        expected = run(cms.probe)
        # The new runner must exercise the Python plugin itself.
        with patch.object(cms, "probe", side_effect=AssertionError("legacy runner")):
            actual = run(probe)
        self.assertEqual(actual, expected)
        return actual

    def test_generated_xml_json_hb_and_type4_match_all_requests(self):
        for kind in (0, 1, 3, 4):
            with self.subTest(kind=kind):
                replies = demo._catalogue(1 if kind == 3 else kind, API)
                site = SITE if kind == 3 else {"type": kind, "api": API}
                stages, urls, calls = self.check_parity(site, replies)
                self.assertEqual(len(calls), 5 if kind == 4 else 4)
                self.assertTrue(all(s["status"] == "OK" for s in stages.values()))
                self.assertEqual(urls, [demo.STREAM])

    def test_category_retry_missed_search_multiple_lines_and_duplicates(self):
        groups = [
            {"type_id": 1, "type_name": "电影"},
            {"type_id": 2, "type_name": "纪录片", "type_pid": 1},
        ]
        home = json.dumps({"class": groups}).encode()
        web = demo.ROOT + "page"
        detail = dict(
            BASE,
            vod_play_from="main$$$other$$$dup",
            vod_play_url=f"One${web}$$$Two${demo.STREAM}#Three${web}$$$Four${web}",
        )
        site = {"type": 1, "api": API + "?ac=list"}
        s, urls, calls = self.check_parity(
            site, [home, rows(), rows(BASE), rows(dict(BASE, vod_name="其他")), rows(detail)]
        )
        self.assertEqual(s["category"]["initialStatus"], "EMPTY")
        self.assertEqual(s["search"]["status"], "NO_MATCH")
        self.assertEqual(s["detail"]["episodes"], 4)
        self.assertEqual(urls, [web, demo.STREAM])
        self.assertEqual(len(calls), 5)

    def test_errors_and_disabled_search(self):
        for replies in (
            [Failure("HTTP_403")],
            [rows(BASE), rows(dict(BASE, vod_name="不同片名"))],
            [b"bad input"],
            [rows(BASE), rows(BASE, BASE)],
            [rows(BASE), Failure("HTTP_500")],
        ):
            s, links, _ = self.check_parity(dict(SITE, searchable=0), replies)
            self.assertEqual(s["search"]["status"], "DISABLED")
            self.assertFalse(links)
        _, _, calls = self.check_parity(dict(SITE, ext=API + "?token=x"), [])
        self.assertFalse(calls)

    def test_type4_preserves_private_ids_and_resolves_variants(self):
        site = {"type": 4, "api": API + "?type=public", "ext": "{}", "searchable": 0}
        detail = dict(BASE, vod_play_from="source7", vod_play_url="label$privateRef")
        urls = [demo.STREAM, demo.ROOT + "two.mp4"]
        response = json.dumps({"url": json.dumps(["HD", urls[0], "SD", urls[1]])}).encode()
        replies = [rows(BASE), rows(detail), response]
        s, values, _ = self.check_parity(site, replies)
        self.assertEqual(s["resolve"]["direct"], 2)
        self.assertEqual(values, urls)
        spider = Spider(Mock(side_effect=replies))
        spider.init_site(site)
        spider.homeContent(False)
        result = spider.detailContent(["42"])["list"][0]
        for private in ("privateRef", "source7", "label", "://"):
            self.assertNotIn(private, json.dumps(result))
        group = result["vod_play_from"]
        ref = result["vod_play_url"].split("$", 1)[1]
        self.assertEqual(spider.playerContent(group, ref, [])["urls"], urls)
        for failure in (
            Failure("HTTP_403"),
            b"{}",
            b"invalid",
            json.dumps({"url": demo.STREAM, "header": {"Cookie": "x"}}).encode(),
        ):
            _, values, _ = self.check_parity(site, replies[:2] + [failure])
            self.assertFalse(values)


class PythonSpiderTests(unittest.TestCase):
    def test_offline_catalogue_to_player_preserves_adapter_candidates(self):
        with patch("socket.getaddrinfo", side_effect=AssertionError("no DNS")):
            spider, replies = fixture()
            self.assertEqual(spider.getDependence(), [])
            self.assertIsNone(spider.localProxy({}))
            spider._fetch.assert_not_called()
            home = spider.homeContent(True)
            self.assertEqual(spider.homeVideoContent()["list"], home["list"])
            self.assertEqual(spider._fetch.call_count, 1)
            tid = home["class"][0]["type_id"]
            self.assertEqual(spider.categoryContent(tid, "1", False, {})["list"], home["list"])
            search = spider.searchContent("自然", False)
            self.assertEqual((search["count"], search["matched"]), (1, 1))
            detail = spider.detailContent([search["list"][0]["vod_id"]])["list"][0]
            self.assertNotIn("://", detail["vod_play_url"])
            ref = detail["vod_play_url"].split("$", 1)[1]
            result = spider.playerContent(detail["vod_play_from"], ref, [])
            self.assertEqual(result, {"parse": 0, "jx": 0, "url": demo.STREAM})
            self.assertEqual(spider._fetch.call_count, 4)
            stages, urls = cms.probe(SITE, replies.__getitem__, "自然")
            self.assertEqual(urls, [result["url"]])
            self.assertEqual(stages["search"]["matched"], search["matched"])
            self.assertTrue(all(row["status"] == "OK" for row in stages.values()))

    def test_play_groups_are_bound_to_returned_episode_ids(self):
        page = demo.ROOT + "watch/one"
        other = demo.ROOT + "two.mp4"
        item = dict(
            BASE,
            vod_play_from="web$$$hls$$$网盘",
            vod_play_url=f"One${page}$$$A${demo.STREAM}#B${other}$$$X${other}",
        )
        fetch = Mock(side_effect=[rows(BASE), rows(item)])
        spider = Spider(fetch)
        spider.init(API)
        spider.homeContent(False)
        detail = spider.detailContent(["42"])["list"][0]
        self.assertEqual(detail["vod_play_from"], "web$$$hls")
        web, hls = detail["vod_play_url"].split("$$$")
        self.assertEqual(spider.playerContent("web", web.split("$")[1], [])["parse"], 1)
        ids = [s.split("$", 1)[1] for s in hls.split("#")]
        self.assertEqual([spider.playerContent("hls", i, [])["url"] for i in ids], [demo.STREAM, other])
        for flag, ref in [("web", ids[0]), ("hls", demo.STREAM), ("hls", "missing")]:
            with self.assertRaises(ValueError):
                spider.playerContent(flag, ref, [])
        spider.destroy()
        with self.assertRaises(ValueError):
            spider.playerContent("hls", ids[0], [])
        with self.assertRaises(RuntimeError):
            spider.homeContent(False)
        self.assertEqual(fetch.call_count, 2)

    def test_rejects_config_and_unlisted_requests_without_io(self):
        with self.assertRaises(ValueError):
            Spider().init(API)
        fetch = Mock()
        spider = Spider(fetch)
        for ext in [
            API + "?key=private",
            "http://localhost/api.php/provide/vod/",
            "https://pan.quark.cn/api.php/provide/vod/",
            API + "config.js",
            {"api": API, "cookie": "private"},
        ]:
            with self.assertRaises(ValueError):
                spider.init(ext)
        spider.init(API)
        self.assertEqual(spider.detailContent(["not-listed", "../bad"]), {"list": []})
        with self.assertRaises(ValueError):
            spider.categoryContent("1", 1, False, {})
        for term in ["音乐", "夸克网盘", "http://example.org/", ""]:
            with self.assertRaises(ValueError):
                spider.searchContent(term, False)
        fetch.assert_not_called()

    def test_title_mismatch_and_unsafe_episodes_never_appear(self):
        private = (
            "https://pan.quark.cn/s/1",
            "http://127.0.0.1/index.m3u8",
            demo.STREAM + "?auth=private",
            demo.ROOT + "music.mp3",
        )
        item = dict(BASE, vod_play_from="line", vod_play_url="#".join(private))
        fetch = Mock(side_effect=[rows(BASE), rows(dict(item, vod_name="Other")), rows(item)])
        spider = Spider(fetch)
        spider.init(API)
        spider.homeContent(False)
        self.assertEqual(spider.detailContent([42])["list"], [])
        detail = spider.detailContent(["42"])["list"][0]
        self.assertEqual(detail["vod_play_url"], "")

    def test_queries_are_bounded_and_nonmatching_titles_not_selected(self):
        replies = {API + "?wd=nature&ac=detail&pg=2": rows(BASE)}
        spider = Spider(replies.__getitem__)
        spider.init(API)
        search = spider.searchContent("nature", False, 2)
        self.assertEqual((search["count"], search["matched"], search["list"]), (1, 0, []))
        self.assertEqual(spider.detailContent(["42"]), {"list": []})
        with self.assertRaises(ValueError):
            spider.searchContent("nature", False, "2&admin=1")
        oversized = Spider(lambda _: b"x" * (MAX_BYTES + 1))
        oversized.init(API)
        with self.assertRaises(ValueError):
            oversized.homeContent(False)


if __name__ == "__main__":
    unittest.main()
