"""Offline tests for the standalone Python 3.8 X3 adapter."""

import json
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from player import py_discovery as player


ROOT = "https://raw.githubusercontent.com/example/media/main/public/"
CATALOG = ROOT + "catalog.json"


def video(number, category="1"):
    # The wire format of discovery.server.vod, without importing the host's
    # newer Python dependencies into the Android 3.8 test environment.
    return {"vod_id": str(number), "vod_name": "山海 Film %d" % number,
            "vod_content": "介绍", "vod_pic": "https://img.example.org/cover.png",
            "vod_remarks": "media.example.org", "type_id": category,
            "type_name": "自然" if category == "1" else "历史",
            "vod_play_from": "直连",
            "vod_play_url": "播放$https://media.example.org/%d.mp4?q=%%2B" % number}


class StaticPlayerTest(unittest.TestCase):
    def setUp(self):
        self.spider = player.Spider()
        self.response = MagicMock(status=200)
        self.response.__enter__.return_value = self.response
        self.headers = {}
        self.response.getheader.side_effect = self.headers.get
        self.response.read.side_effect = lambda n: self.body[:n]
        self.body = json.dumps({"list": [video(1)]}).encode()
        certifi = SimpleNamespace(where=lambda: "test-ca.pem")
        for stub in (patch.dict(sys.modules, {"certifi": certifi}),
                     patch.object(player.ssl, "create_default_context"),
                     patch.object(player, "HTTPSConnection")):
            stub.start()
            self.addCleanup(stub.stop)
        self.connection = player.HTTPSConnection.return_value
        self.connection.getresponse.return_value = self.response

    def load(self, rows):
        self.body = json.dumps({"list": rows}, ensure_ascii=False).encode()
        self.headers["Content-Length"] = str(len(self.body))
        # pyramid/app.py's init path for a standalone Spider.
        self.assertEqual([], self.spider.getDependence())
        self.spider.extend = CATALOG
        self.spider.init(CATALOG)

    def test_x3_home_category_search_and_direct_playback(self):
        self.load([video(n) for n in range(21)] + [video(21, "2")])
        player.ssl.create_default_context.assert_called_once_with(cafile="test-ca.pem")
        player.HTTPSConnection.assert_called_once_with(
            "raw.githubusercontent.com", timeout=8, context=player.ssl.create_default_context.return_value)
        self.connection.request.assert_called_once_with(
            "GET", "/example/media/main/public/catalog.json", headers={"Accept-Encoding": "identity"})
        self.response.read.assert_called_once_with(player.MAX_BYTES + 1)
        self.connection.close.assert_called_once()
        home = self.spider.homeContent(True)
        self.assertEqual([{"type_id": "1", "type_name": "自然"},
                          {"type_id": "2", "type_name": "历史"}], home["class"])
        self.assertEqual(20, len(home["list"]))
        self.assertEqual(22, home["total"])
        self.assertEqual(home["list"], self.spider.homeVideoContent()["list"])
        page = self.spider.categoryContent("1", "2", True, {})
        self.assertEqual((2, 2, 21), (page["page"], page["pagecount"], page["total"]))
        self.assertEqual(["20"], [v["vod_id"] for v in page["list"]])
        self.assertFalse(self.spider.categoryContent("1", "3", False, {})["list"])
        self.assertFalse(self.spider.categoryContent("unknown", "1", False, {})["list"])
        self.assertEqual(1, self.spider.categoryContent("2", "bad", False, {})["page"])
        self.assertEqual(["21"], [v["vod_id"] for v in self.spider.searchContent("  海 FILM 21 ", True)["list"]])
        self.assertEqual(2, len(self.spider.searchContent("山海", False, "2")["list"]))
        self.assertFalse(self.spider.searchContent("no result", False)["list"])
        detail = self.spider.detailContent(["21", "unknown", "3"])
        self.assertFalse(detail.get("msg"))
        self.assertEqual(["21", "3"], [v["vod_id"] for v in detail["list"]])
        item = detail["list"][0]
        self.assertEqual("介绍", item["vod_content"])
        self.assertEqual("播放$21", item["vod_play_url"])
        self.assertEqual({"parse": 0, "jx": 0, "url": "https://media.example.org/21.mp4?q=%2B"},
                         self.spider.playerContent(item["vod_play_from"], "21", []))
        self.connection.request.assert_called_once()

    def test_only_catalog_ids_play_and_no_proxy_or_extra_requests(self):
        self.load([video(1)])
        for key in ("2", "https://other.example.org/video.mp4", "https://media.example.org/1.mp4?q=%2B"):
            self.assertEqual([], self.spider.detailContent([key])["list"])
            with self.assertRaises(ValueError):
                self.spider.playerContent("直连", key, [])
        self.assertIsNone(self.spider.localProxy({"url": CATALOG}))
        self.spider.destroy()
        self.assertFalse(self.spider.homeContent(False)["list"])
        with self.assertRaises(ValueError):
            self.spider.playerContent("直连", "1", [])
        self.connection.request.assert_called_once()

    def test_bad_entries_skipped_and_unrecognized_fields_stripped(self):
        urls = ["file:///movie.mp4", "https://user@other.org/file.mp4", "proxy://local",
                "https://media.example.org/plugin.py", "https://media.example.org/a.mp4#x$http://a.mp4",
                "https://media.example.org/evil|x.mp4", "https://media.example.org:bad/file.mp4"]
        rows = [dict(video(i), vod_play_url="播放$" + url) for i, url in enumerate(urls)]
        rows.extend([None, {}, dict(video(11), type_id="2147483648"), dict(video(12), vod_id="a#b"),
                     dict(video(13), vod_play_url="播放$https://media.example.org/clip.m3u8",
                          vod_pic="file:///image.png", action="unexpected"), video(13)])
        self.load(rows)
        result = self.spider.homeContent(True)
        self.assertEqual(1, result["total"])
        self.assertNotIn("action", result["list"][0])
        self.assertNotIn("vod_pic", result["list"][0])
        self.assertEqual("https://media.example.org/clip.m3u8", self.spider.playerContent("直连", "13", [])["url"])

    def test_catalog_location_checked_before_request(self):
        for invalid in ("", None, [], "file:///catalog.json", CATALOG.replace("https:", "http:"),
                        CATALOG.replace(".com/", ".com.example/"), CATALOG.replace(".com/", ".com:443/"),
                        CATALOG.replace("https://", "https://user@"), ROOT + "other.json", ROOT + "../catalog.json",
                        CATALOG + "?v=1", CATALOG + "#hash", ROOT + "%2e%2e/catalog.json"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.spider.init(invalid)
        player.HTTPSConnection.assert_not_called()

    def test_redirects_errors_encoded_and_oversized_responses_rejected_before_read(self):
        for status in (206, 301, 302, 307, 308, 404, 500):
            self.response.status = status
            with self.subTest(status=status), self.assertRaises(ValueError):
                self.spider.init(CATALOG)
        self.assertEqual(7, self.connection.request.call_count)
        self.response.status = 200
        for name, value in (("Content-Length", str(player.MAX_BYTES + 1)),
                            ("Content-Length", "-1"), ("Content-Encoding", "gzip")):
            self.headers.clear()
            self.headers[name] = value
            with self.assertRaises(ValueError):
                self.spider.init(CATALOG)
        self.response.read.assert_not_called()

    def test_missing_or_misleading_length_and_invalid_json(self):
        self.body += b" " * player.MAX_BYTES
        with self.assertRaises(ValueError):
            self.spider.init(CATALOG)
        self.response.read.assert_called_once_with(player.MAX_BYTES + 1)
        self.headers["Content-Length"] = "1000"
        self.body = b'{"list":[]}'
        with self.assertRaises(ValueError):
            self.spider.init(CATALOG)
        self.headers.clear()
        for self.body in (b'{"list":{}}', b"null", b"<html>", b"\xff"):
            with self.assertRaises(ValueError):
                self.spider.init(CATALOG)
        self.load([])
        self.assertEqual([], self.spider.homeContent(False)["class"])


if __name__ == "__main__":
    unittest.main()
