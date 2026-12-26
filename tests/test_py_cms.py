"""Offline fixtures for the standalone X3 Spider. No actual endpoint or media."""
import ast
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from player import py_cms as plugin

API = "https://cms.example.org/api.php/provide/vod/?ac=list"
XML = "https://cms.example.org/api.php/provide/vod/at/xml/"
VIDEO = "https://video.example.org/test/index.m3u8"
PIN = plugin._sha("video.example.org")
ITEM = {"vod_id": 42, "vod_name": "自然测试", "type_name": "纪录片"}
CLASSES = [{"type_id": i, "type_name": title}
           for i, title in enumerate(["音乐", "夸克网盘", "纪录片"])]


def body(*rows):
    return json.dumps({"class": CLASSES, "list": rows, "page": "1", "limit": 20}).encode()


class StandaloneSpiderTests(unittest.TestCase):
    def setUp(self):
        self.spider = plugin.Spider()
        for stub in (
            patch.dict(plugin._ENDPOINTS, {plugin._sha(API): ("json", PIN),
                                         plugin._sha(XML): ("xml", PIN)}, clear=True),
            patch.object(plugin.socket, "getaddrinfo", return_value=[
                (0, 0, 0, "", ("1.1.1.1", 443))]),
            patch.object(plugin, "HTTPSConnection"),
        ):
            stub.start()
            self.addCleanup(stub.stop)

    def test_python38_standalone_syntax(self):
        source = Path(plugin.__file__).read_text(encoding="utf-8")
        tree = ast.parse(source, feature_version=8)
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                self.assertEqual(node.level, 0)
                self.assertNotIn(node.module.split(".")[0], ("discovery", "audit_tools", "unix_tvbox"))

    def test_json_catalogue_to_local_episode_id(self):
        detail = dict(ITEM, vod_play_from="origin$$$second",
                      vod_play_url="Label$" + VIDEO + "#Two$" + VIDEO + "$$$One$" + VIDEO)
        with patch.object(plugin, "_fetch", side_effect=[
            body(ITEM), body(ITEM), body(ITEM, dict(ITEM, vod_name="其他")), body(detail)
        ]) as fetch:
            self.assertEqual(self.spider.getDependence(), [])
            self.spider.init(API)
            fetch.assert_not_called()
            home = self.spider.homeContent(True)
            self.assertEqual(home["class"], [{"type_id": "2", "type_name": "纪录片"}])
            self.assertEqual(self.spider.homeVideoContent()["list"], home["list"])
            self.assertEqual(home["page"], 1)
            self.assertEqual(self.spider.categoryContent("2", "1", False, {})["list"], home["list"])
            results = self.spider.searchContent("自然", False)
            self.assertEqual((results["count"], results["matched"]), (2, 1))
            d = self.spider.detailContent(["42"])["list"][0]
            self.assertNotIn(VIDEO, json.dumps(d))
            self.assertNotIn("origin", d["vod_play_from"])
            groups = d["vod_play_from"].split("$$$")
            self.assertEqual(len(groups), 2)
            ref = d["vod_play_url"].split("#", 1)[0].split("$", 1)[1]
            self.assertEqual(self.spider.playerContent(groups[0], ref, []),
                             {"parse": 0, "jx": 0, "url": VIDEO})
            for flag, invalid in ((groups[0], VIDEO), (groups[1], ref)):
                with self.assertRaises(ValueError):
                    self.spider.playerContent(flag, invalid, [])
            self.assertIsNone(self.spider.localProxy({"url": VIDEO}))
            self.spider.destroy()
            with self.assertRaises(ValueError):
                self.spider.playerContent(groups[0], ref, [])
            prefix = API.partition("?")[0] + "?"
            self.assertEqual([call.args[0] for call in fetch.call_args_list], [
                API, prefix + "ac=detail&t=2&pg=1",
                prefix + "wd=%E8%87%AA%E7%84%B6&ac=detail", prefix + "ac=detail&ids=42"])
        plugin.HTTPSConnection.assert_not_called()

    def test_xml_and_explicitly_unsupported_search(self):
        raw = ('<rss><class><ty id="7">电影</ty></class><list pagesize="20" recordcount="25">'
               '<video><name>自然测试</name><id>42</id><type>电影</type>'
               '<dl><dd flag="one"><![CDATA[片段$' + VIDEO + ']]></dd></dl>'
               '</video></list></rss>').encode()
        with patch.object(plugin, "_fetch", side_effect=[
            raw, raw, "暂不支持搜索。".encode(), raw
        ]) as fetch:
            self.spider.init(XML)
            home = self.spider.homeContent(True)
            self.assertEqual((home["limit"], home["total"]), (20, 25))
            self.spider.categoryContent(7, 1, True, {})
            with self.assertRaises(plugin.SearchUnsupported):
                self.spider.searchContent("自然", False)
            detail = self.spider.detailContent([42])["list"][0]
            ref = detail["vod_play_url"].split("$")[1]
            self.assertEqual(self.spider.playerContent(detail["vod_play_from"], ref, [])["url"], VIDEO)
            self.assertEqual([call.args[0] for call in fetch.call_args_list], [
                XML, XML + "?ac=videolist&t=7&pg=1", XML + "?wd=%E8%87%AA%E7%84%B6",
                XML + "?ac=videolist&ids=42"])
        for raw in (b"<!DOCTYPE rss><rss><list/></rss>", b'<!ENTITY x "example"><rss><list/></rss>'):
            with self.assertRaises(ValueError):
                plugin._parse(raw, True)

    def test_exact_binding_and_no_arbitrary_requests(self):
        for value in (API.replace("https:", "http:"), API + "&token=private", API + "#x",
                      API.replace("cms.", "user@cms."), API.replace("vod/", "vod/../"),
                      API.replace("cms.", "mirror."), {}, {"api": API}, "proxy://api"):
            with self.assertRaises(ValueError):
                self.spider.init(value)
        self.spider.init(API)
        self.assertFalse(self.spider.detailContent(["42", "http://127.0.0.1"])["list"])
        with self.assertRaises(ValueError):
            self.spider.categoryContent("1", 1, False, {})
        for key in ("", "网盘", "音乐", "x&y=2", "https://cms.example.org/"):
            with self.assertRaises(ValueError):
                self.spider.searchContent(key, False)
        with self.assertRaises(ValueError):
            plugin._fetch("https://mirror.example.org/unapproved")
        plugin.socket.getaddrinfo.assert_not_called()
        plugin.HTTPSConnection.assert_not_called()

    def test_credentials_proxies_drives_and_unknown_media_hosts(self):
        self.assertTrue(plugin._media(VIDEO, PIN))
        for url in (VIDEO + "?auth=secret", VIDEO + "#frag", VIDEO.replace("https:", "http:"),
                    VIDEO.replace("/test/", "/proxy/"), VIDEO.replace("/test/", "/../"),
                    VIDEO.replace("/test/", "/a%2fb/"), VIDEO.replace("video.", "u@video."),
                    "proxy://video", "https://pan.quark.cn/test.m3u8", "http://127.0.0.1/one.mp4",
                    "https://other.example.org/test.m3u8", VIDEO + ".js"):
            self.assertFalse(plugin._media(url, PIN))
        self.assertFalse(plugin._media(VIDEO, ""))
        detail = dict(ITEM, vod_play_from="夸克网盘", vod_play_url="One$" + VIDEO)
        with patch.object(plugin, "_fetch", side_effect=[body(ITEM), body(detail),
                                                        body(dict(detail, vod_id=7))]):
            self.spider.init(API)
            self.spider.homeContent(False)
            self.assertEqual(self.spider.detailContent([42])["list"][0]["vod_play_url"], "")
            self.assertFalse(self.spider.detailContent([42])["list"])

    def test_tls_bounded_get_and_no_redirects(self):
        conn = plugin.HTTPSConnection.return_value
        conn.sock.getpeername.return_value = ("1.1.1.1", 443)
        response = MagicMock(status=200)
        response.__enter__.return_value = response
        conn.getresponse.return_value = response
        headers = {}
        response.getheader.side_effect = headers.get
        response.read.return_value = body(ITEM)
        with patch.dict(sys.modules, {"certifi": SimpleNamespace(where=lambda: "ca.pem")}), \
                patch.object(plugin.ssl, "create_default_context") as context:
            self.assertEqual(plugin._fetch(API), body(ITEM))
            context.assert_called_once_with(cafile="ca.pem")
            plugin.HTTPSConnection.assert_called_once_with(
                "cms.example.org", timeout=8, context=context.return_value)
            conn.request.assert_called_once_with("GET", "/api.php/provide/vod/?ac=list",
                                                 headers={"Accept-Encoding": "identity"})
            response.read.assert_called_once_with(plugin.MAX_BYTES + 1)
            response.read.reset_mock()
            for status in (206, 301, 302, 403, 500):
                response.status = status
                with self.assertRaises(ValueError):
                    plugin._fetch(API)
            response.status = 200
            headers["Content-Length"] = str(plugin.MAX_BYTES + 1)
            with self.assertRaises(ValueError):
                plugin._fetch(API)
            response.read.assert_not_called()
            headers.clear()
            response.read.return_value = b"x" * (plugin.MAX_BYTES + 1)
            with self.assertRaises(ValueError):
                plugin._fetch(API)
            plugin.socket.getaddrinfo.return_value = [(0, 0, 0, "", ("127.0.0.1", 443))]
            with self.assertRaises(ValueError):
                plugin._fetch(API)


if __name__ == "__main__":
    unittest.main()
