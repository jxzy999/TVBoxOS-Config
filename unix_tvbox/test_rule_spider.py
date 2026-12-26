"""Direct and probe-level tests for the Python Web/JS Spider, with no network."""

import hashlib
import json
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from unix_tvbox import js, rule_spider, web
from unix_tvbox.http import Failure
from unix_tvbox.rule_spider import Spider
from unix_tvbox.test_web import DETAIL, LIST, PQ, ROOT, SITE


def payload(doc):
    return json.dumps(doc).encode()


class RuleSpiderTests(unittest.TestCase):
    def web(self, fetch):
        spider = Spider(fetch, sid="L00-S001", site=SITE)
        spider.init(PQ)
        fetch.assert_not_called()
        return spider

    def javascript(self, fetch, sid):
        site = {"type": 3, "api": "fixture.js"}
        digest = hashlib.sha256(payload([site["api"], None])).hexdigest()
        with (
            patch.dict(js._SITES, {sid: (js._SITES[sid][0], digest)}),
            patch.object(js, "_menu", return_value={"groups": 4}),
        ):
            spider = Spider(fetch, sid=sid, site=site, cache=Path("."))
            spider.init()
        fetch.assert_not_called()
        return spider

    def test_web_lazy_home_to_episode_selection(self):
        fetch = Mock(side_effect=[LIST, DETAIL])
        spider = self.web(fetch)
        result = spider.homeContent(False)
        self.assertEqual(result["class"], [{"type_id": "7", "type_name": "电影"}])
        self.assertEqual(result["list"], spider.homeVideoContent()["list"])
        self.assertEqual(result["list"][0]["vod_name"], "Test")
        self.assertNotIn(ROOT, json.dumps(result))
        self.assertEqual(list(spider.stages), ["home"])
        fetch.assert_called_once_with(ROOT)

        detail = spider.detailContent([result["list"][0]["vod_id"]])["list"][0]
        self.assertEqual(fetch.call_args.args[0], ROOT + "v/12.html")
        self.assertNotIn(ROOT, json.dumps(detail))
        episodes = dict(part.split("$") for part in detail["vod_play_url"].split("#"))
        self.assertEqual(list(episodes), ["One", "Two"])
        flag = detail["vod_play_from"]
        self.assertEqual(
            spider.playerContent(flag, episodes["One"], []),
            {"parse": 1, "jx": 0, "url": ROOT + "watch/1"},
        )
        self.assertEqual(
            spider.playerContent(flag, episodes["Two"], []),
            {"parse": 0, "jx": 0, "url": ROOT + "stream/2.m3u8"},
        )
        self.assertIsNone(spider.localProxy({}))
        self.assertEqual(fetch.call_count, 2)
        self.assertNotIn(ROOT, json.dumps(spider.stages))

    def test_web_search_only_and_reject_unissued_ids(self):
        fetch = Mock(side_effect=[LIST, DETAIL])
        spider = self.web(fetch)
        hit = spider.searchContent("Test", False)["list"][0]
        self.assertEqual(hit["vod_name"], "Test")
        fetch.assert_called_once_with(ROOT + "search?wd=Test")
        self.assertEqual(spider.detailContent([ROOT + "v/12.html"]), {"list": []})
        with self.assertRaises(ValueError):
            spider.categoryContent("8", "1", False, {})
        with self.assertRaises(ValueError):
            spider.categoryContent("7", "2", False, {})
        detail = spider.detailContent([hit["vod_id"]])["list"][0]
        episode = detail["vod_play_url"].split("#")[0].split("$")[1]
        for flag, value in (("other", episode), (detail["vod_play_from"], ROOT + "hidden")):
            with self.assertRaises(ValueError):
                spider.playerContent(flag, value, [])
        spider.destroy()
        with self.assertRaises(RuntimeError):
            spider.homeContent(False)
        spider.init(PQ)
        with self.assertRaises(ValueError):
            spider.playerContent(detail["vod_play_from"], episode, [])
        self.assertEqual(fetch.call_count, 2)

    def test_web_call_stops_after_restriction(self):
        fetch = Mock(side_effect=Failure("HTTP_429"))
        spider = self.web(fetch)
        self.assertEqual(spider.categoryContent("7", 1, False, {})["list"], [])
        self.assertEqual(spider.searchContent("Test", False)["list"], [])
        self.assertEqual(spider.homeContent(False)["list"], [])
        self.assertEqual(spider.stages["category"]["status"], "HTTP_429")
        self.assertEqual(spider.stages["home"]["status"], "SKIPPED")
        fetch.assert_called_once_with(ROOT + "list/7-1.html")

    def test_js_search_title_and_watch_page_are_not_a_direct_stream(self):
        result = {"commonData": {"showId": "abc", "titleDTO": {"displayName": "自然纪录片"}}}
        fetch = Mock(
            side_effect=[
                payload({"pageComponentList": [result]}),
                payload({"sourceName": "优酷", "serisesList": [{"videoId": "episode1"}]}),
            ]
        )
        spider = self.javascript(fetch, "L05-S017")
        home = spider.homeContent(False)
        self.assertEqual(home["class"], [{"type_id": "电视剧", "type_name": "电视剧"}])
        self.assertEqual(home["list"], [])
        fetch.assert_not_called()
        hit = spider.searchContent("自然", False)["list"][0]
        self.assertEqual(hit["vod_name"], "自然纪录片")
        self.assertEqual(fetch.call_count, 1)
        detail = spider.detailContent([hit["vod_id"]])["list"][0]
        self.assertIn("showIds=abc", fetch.call_args.args[0])
        answer = spider.playerContent(detail["vod_play_from"], detail["vod_play_url"].split("$")[1], [])
        self.assertEqual(answer["url"], "https://v.youku.com/v_show/id_episode1.html")
        self.assertEqual(answer["parse"], 1)
        self.assertEqual(spider.stages["resolve"]["status"], "NEEDS_PARSE")
        self.assertEqual(fetch.call_count, 2)

    def test_js_local_detail_only_resolves_on_player_request(self):
        link = "https://cdn.example.org/fixture.mp4"
        fetch = Mock(
            side_effect=[
                payload({"data": {"list": [{"gid": "x", "data": {"title": "新闻"}}]}}),
                payload({"data": {"video_stream": [{"stream_url": link}]}}),
            ]
        )
        spider = self.javascript(fetch, "L13-S108")
        tid = spider.homeContent(False)["class"][0]["type_id"]
        item = spider.categoryContent(tid, "1", False, {})["list"][0]
        self.assertEqual(item["vod_name"], "新闻")
        detail = spider.detailContent([item["vod_id"]])["list"][0]
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(spider.stages["detail"]["status"], "LOCAL_DETAIL")
        self.assertNotIn("resolve", spider.stages)
        ref = detail["vod_play_url"].split("$")[1]
        self.assertEqual(spider.playerContent(detail["vod_play_from"], ref, [])["url"], link)
        self.assertEqual(fetch.call_count, 2)
        self.assertNotIn(link, str(fetch.call_args_list))
        self.assertNotIn(link, str(spider.stages))

    def test_probe_drives_real_spider_and_keeps_private_links_separate(self):
        fetch = Mock(side_effect=[LIST, LIST, LIST, DETAIL])
        calls = []

        class TrackingSpider(Spider):
            def playerContent(self, flag, id, vipFlags):
                calls.append(id)
                return super().playerContent(flag, id, vipFlags)

        with patch.object(rule_spider, "Spider", TrackingSpider):
            report, links = web.probe("L00-S001", SITE, PQ, fetch, "Test")
        self.assertEqual(len(set(calls)), 2)
        self.assertEqual(links, [ROOT + "watch/1", ROOT + "stream/2.m3u8"])
        self.assertNotIn(ROOT, json.dumps(report))
        self.assertNotIn("Test", json.dumps(report))


if __name__ == "__main__":
    unittest.main()
