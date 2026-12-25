import io
import json
import os
import unittest
from email.message import Message
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from discovery.network import Client, search


SITE = "https://tv.example"
CDN = "https://videos.example"


def reply(status=200, data=b"", **headers):
    response = io.BytesIO(data)
    response.status = status
    response.headers = Message()
    for key, value in headers.items():
        response.headers[key.replace("_", "-")] = value
    return response


class NetworkTests(unittest.TestCase):
    def setUp(self):
        opener = patch("discovery.network._opener.open")
        self.open = opener.start()
        self.addCleanup(opener.stop)
        self.client = Client([SITE, CDN], delay=0)

    def urls(self):
        return [call.args[0].full_url for call in self.open.call_args_list]

    def test_exact_origins(self):
        client = Client([SITE + ":443/", "http://192.168.1.2:8000", "http://[::1]", "http://nas"])
        for url in ["HTTPS://TV.EXAMPLE:443/a", SITE, "http://192.168.1.2:8000/x",
                    "http://[::1]:80/x", "http://nas/feed"]:
            self.assertTrue(client.allowed(url), url)
        for url in ["http://tv.example/a", SITE + ":8000", "https://sub.tv.example", SITE + ".evil",
                    "http://192.168.1.2", "https://a@tv.example", "https://tv.example@other.example/",
                    "ftp://tv.example/", SITE + "/a\nb", SITE + "\\x", SITE + "/%xx",
                    "http://[::1]evil", SITE + ":", "//tv.example/"]:
            self.assertFalse(client.allowed(url), url)
            with self.assertRaises(ValueError):
                client.get(url)
        self.open.assert_not_called()

    def test_bad_configuration(self):
        for origin in [SITE + "/catalog", SITE + "?a=1", SITE + "#part", "http://u:p@example",
                       "http://127.1", "http://127.0.0.01", "http://0x7f000001", "http://*.example",
                       "http://0.0.0.0", "http://[::]", "http://224.0.0.1", "file:///tmp",
                       "https://bad host", "https://[::1", SITE + ":0", SITE + ":65536"]:
            with self.subTest(origin=origin), self.assertRaises(ValueError):
                Client([origin])
        for kwargs in ({"delay": -1}, {"timeout": 0}, {"delay": float("nan")}):
            with self.assertRaises(ValueError):
                Client([SITE], **kwargs)

    def test_redirects_checked_before_request(self):
        self.open.side_effect = [reply(404), reply(301, location="/watch"), reply(307, location=CDN + "/1"),
                                 reply(data=b"User-agent: *\nDisallow: /private"),
                                 reply(data=b"page", content_type="text/html; charset=UTF-8")]
        self.assertEqual(self.client.get(SITE + "/电影#t=2"),
                         (b"page", CDN + "/1", "text/html; charset=UTF-8"))
        self.assertEqual(self.urls(), [SITE + "/robots.txt", SITE + "/%E7%94%B5%E5%BD%B1", SITE + "/watch",
                                       CDN + "/robots.txt", CDN + "/1"])
        self.open.side_effect = [reply(302, location=CDN + "/private/movie"), reply(308, location="//outside.example/")]
        with self.assertRaises(OSError):
            self.client.get(SITE + "/a")
        with self.assertRaises(ValueError):
            self.client.get(SITE + "/b")
        self.assertEqual(self.urls()[5:], [SITE + "/a", SITE + "/b"])

    def test_redirect_to_plugin_is_not_fetched(self):
        self.open.side_effect = [reply(404), reply(302, location="/plugin%2Ejar")]
        with self.assertRaises(ValueError):
            self.client.get(SITE + "/config")
        self.assertEqual(self.urls(), [SITE + "/robots.txt", SITE + "/config"])

    def test_robots_unavailable_or_redirected(self):
        self.open.side_effect = [reply(503), reply(301, location="//unapproved.example/robots.txt")]
        for site in (SITE, SITE, CDN):
            self.assertFalse(self.client.probe(site + "/item.mp4"))
        self.assertEqual(self.urls(), [SITE + "/robots.txt", CDN + "/robots.txt"])

    def test_throttle_and_robots_cache(self):
        client = Client([SITE, CDN], delay=0.5)
        self.open.side_effect = [reply(data=b"User-agent: *\nCrawl-delay: 2\nRequest-rate: 1/3"),
                                 reply(), reply(), reply(404), reply()]
        with patch("discovery.network.time.monotonic", return_value=1), patch("discovery.network.time.sleep") as sleep:
            for url in [SITE + "/a", SITE + "/b", CDN + "/c"]:
                client.get(url)
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [3, 3, 0.5])
        self.assertEqual(self.urls().count(SITE + "/robots.txt"), 1)

    def test_robots_policy_refresh_after_failure_and_success(self):
        self.open.side_effect = [reply(503), reply(404), reply(data=b"ok"),
                                 reply(data=b"User-agent: *\nDisallow: /")]
        with patch("discovery.network.time.monotonic", return_value=100) as clock:
            with self.assertRaises(OSError):
                self.client.get(SITE)
            clock.return_value += 301
            self.assertEqual(self.client.get(SITE)[0], b"ok")
            clock.return_value += 3601
            with self.assertRaisesRegex(OSError, "robots"):
                self.client.get(SITE)

    def test_response_limit_and_redirect_limit(self):
        self.open.side_effect = [reply(404), reply(data=b"x" * (2 * 1024 * 1024 + 1))]
        with self.assertRaisesRegex(OSError, "size"):
            self.client.get(SITE + "/a")
        self.open.side_effect = [reply(302, location="/a") for _ in range(6)]
        with self.assertRaisesRegex(OSError, "redirect"):
            self.client.get(SITE + "/a")

    def test_small_range_get_only(self):
        body = reply(data=b"\0\0\0\x18ftypisom" + b"x" * 10000)
        self.open.side_effect = [reply(404), body, reply(206, data=b"\xef\xbb\xbf#EXTM3U\n#EXT-X-VERSION:3\n"),
                                 reply(data=b"<html>login</html>", content_type="video/mp4"), OSError("offline")]
        with patch.object(body, "read", wraps=body.read) as read:
            self.assertTrue(self.client.probe(SITE + "/movie.mp4"))
            read.assert_called_once_with(4096)
        self.assertTrue(self.client.probe(SITE + "/movie.m3u8"))
        self.assertFalse(self.client.probe(SITE + "/bad.mp4"))
        self.assertFalse(self.client.probe(SITE + "/missing"))
        for call in self.open.call_args_list[1:]:
            self.assertEqual(call.args[0].get_header("Range"), "bytes=0-4095")
            self.assertEqual(call.args[0].get_method(), "GET")

    def test_peertube_search(self):
        data = {"data": [{"url": SITE + "/a"}, {"url": SITE + "/a#dup"}, {"url": "file:///no"},
                         {"channel": {"host": "videos.example"}, "uuid": "id"}, None]}
        self.open.return_value = reply(data=json.dumps(data).encode())
        self.assertEqual(search("自然 & 音乐"), [SITE + "/a", CDN + "/videos/watch/id"])
        url = urlsplit(self.urls()[0])
        self.assertEqual(url.hostname, "sepiasearch.org")
        self.assertEqual(parse_qs(url.query)["search"], ["自然 & 音乐"])
        self.assertEqual(self.open.call_count, 1)

    def test_brave_search(self):
        with patch.dict(os.environ, {"BRAVE_API_KEY": ""}), self.assertRaises(ValueError):
            search("test", "brave")
        self.open.assert_not_called()
        data = {"web": {"results": [{"url": SITE + "/page"}]}}
        self.open.side_effect = [reply(302, location=CDN), reply(data=json.dumps(data).encode())]
        with patch.dict(os.environ, {"BRAVE_API_KEY": "test-only"}):
            with self.assertRaises(OSError):
                search("query", "brave")
            self.assertEqual(search("query", "brave"), [SITE + "/page"])
        self.assertEqual(self.open.call_count, 2)
        for call in self.open.call_args_list:
            request = call.args[0]
            self.assertEqual(urlsplit(request.full_url).hostname, "api.search.brave.com")
            self.assertNotIn("test-only", request.full_url)
            self.assertEqual(request.unredirected_hdrs["X-subscription-token"], "test-only")
