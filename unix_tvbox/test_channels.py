"""Synthetic live inventory and candidate checks, with no network requests."""

import json
import unittest
from unittest.mock import Mock, patch

from audit_tools.inventory_settings import fingerprint
from unix_tvbox import channels
from unix_tvbox.http import Failure

BASE = "https://example.org/sources/config.json"
LIST = "https://example.org/sources/lives/channels.txt"
URL = "https://news.example.org/live/index.m3u8"
SID = "L77-L004"


class ChannelTest(unittest.TestCase):
    def setUp(self):
        hosts = patch.object(channels, "LIVE_HOSTS", {"news.example.org"})
        hosts.start()
        self.addCleanup(hosts.stop)

    def from_text(self, text):
        fetch = Mock(return_value=text.encode())
        result = channels.probe(SID, {"url": "./lives/channels.txt"}, BASE, fetch)
        fetch.assert_called_once_with(LIST, limit=channels.LIMIT)
        return result

    def test_txt_matches_android_grouping_and_limits_sample(self):
        other = "https://other.example.org/news.m3u8"
        text = (
            f"公共,#genre#\nCCTV-13,{URL}#{other}\nCCTV-13,{URL}\n浙江卫视,{URL}\n其他,#genre#\nCCTV-13,{URL}"
        )
        stages, urls, rows = self.from_text(text)
        self.assertEqual(stages["home"]["groups"], 2)
        self.assertEqual(stages["home"]["count"], 3)
        self.assertEqual([r["count"] for r in rows], [2, 1, 1])
        self.assertEqual(rows[0]["hash"], fingerprint(sorted([URL, other])))
        self.assertEqual(len({r["id"] for r in rows}), 3)
        self.assertEqual({r["sourceId"] for r in rows}, {SID})
        self.assertEqual(sum(r["sample"] for r in rows), 1)
        self.assertEqual(urls, [URL])
        self.assertNotIn("://", json.dumps(rows))

    def test_m3u_uses_pending_name_and_ignores_app_extensions(self):
        text = f'\ufeff#EXTM3U\n#EXT-X-APTV-TYPE remote\n#EXTINF:-1 group-title="国际",CGTN英语\n{URL}\n{URL.replace("index", "two")}\n'
        _, urls, rows = self.from_text(text)
        self.assertEqual((rows[0]["name"], rows[0]["group"], rows[0]["count"]), ("CGTN英语", "国际", 2))
        self.assertEqual(len(urls), 1)

    def test_inline_no_fetch_or_link_exposure(self):
        fetch = Mock()
        inline = [
            {"name": "CGTN纪录", "urls": [URL]},
            {"name": "CGTN纪录", "url": URL},
            {"name": "=CMD()", "urls": [URL]},
            {"name": "@bad", "urls": [URL]},
            {"name": "＋牌", "urls": [URL]},
            {"name": "账号张三", "urls": [URL]},
            {"name": "https://example.org/secret", "urls": [URL]},
            {"name": "CCTV-13", "group": "12345678901", "urls": [URL]},
        ]
        stages, urls, rows = channels.probe(SID, {"name": "电视", "channels": inline}, BASE, fetch)
        fetch.assert_not_called()
        self.assertEqual((len(rows), rows[0]["count"], urls), (7, 1, [URL]))
        self.assertEqual(stages["resolve"]["count"], 1)
        self.assertTrue(all(not r["sample"] for r in rows[1:]))
        text = json.dumps(rows, ensure_ascii=False)
        for marker in ("CMD", "bad", "＋牌", "张三", "example.org", "12345678901"):
            self.assertNotIn(marker, text)

    def test_never_select_music_unknown_unapproved_or_protected(self):
        for name, address in (
            ("音乐频道", URL),
            ("CCTV15", URL),
            ("未分类", URL),
            ("未知新闻", URL),
            ("CCTV-13", URL.replace("index", "music")),
            ("CGTN", URL + "?token=hidden"),
            ("CGTN", URL.replace("news.example.org", "other.example.org")),
            ("CGTN", URL.replace("news.example.org", "pan.baidu.com")),
            ("CGTN", URL.replace("news.example.org", "127.0.0.1")),
            ("CGTN", URL.replace("https:", "http:")),
        ):
            _, urls, rows = self.from_text(name + "," + address)
            self.assertEqual(urls, [])
            self.assertFalse(rows[0]["sample"])
            self.assertNotIn("hidden", json.dumps(rows))
        _, urls, _ = self.from_text(f"#EXTM3U\n#EXTINF:-1,CCTV-13\n{URL}|Cookie=hidden")
        self.assertEqual(urls, [])

    def test_skips_restricted_sources_before_fetch(self):
        fetch = Mock()
        for entry in (
            {"url": LIST, "name": "音乐所"},
            {"url": LIST, "cookie": "private"},
            {"url": "https://pan.baidu.com/s/public"},
            {"url": "http://127.0.0.1/live.txt"},
            {"url": LIST + "?token=x"},
            {"url": LIST, "api": "csp_plugin"},
            {},
        ):
            stages, urls, rows = channels.probe(SID, entry, BASE, fetch)
            self.assertNotEqual(stages["home"]["status"], "OK")
            self.assertEqual((urls, rows), ([], []))
        fetch.assert_not_called()

    def test_media_is_not_a_channel_list_and_errors_are_redacted(self):
        text = f"#EXTM3U\n#EXT-X-TARGETDURATION:5\n#EXTINF:5,新闻\n{URL}"
        stages, urls, rows = self.from_text(text)
        self.assertEqual((stages["home"]["status"], urls, rows), ("NOT_PLAYLIST", [], []))
        for error, expected in ((Failure("HTTP_451"), "HTTP_451"), (OSError(LIST), "FETCH_FAILED")):
            result = channels.probe(SID, {"url": LIST}, BASE, Mock(side_effect=error))
            self.assertEqual(result[0]["home"]["status"], expected)
            self.assertNotIn(LIST, json.dumps(result))
