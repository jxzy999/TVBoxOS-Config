import unittest

from discovery.public_urls import public_entry, public_url


BASE = "https://media.example"
LIVE = {"type": 0, "name": "综合", "url": BASE + "/直播/央视频.txt", "ua": "TVBox/1.0"}


class PublicUrlTests(unittest.TestCase):
    def test_public_addresses_templates_and_ordinary_parameters(self):
        for url in [LIVE["url"], "http://120.46.39.251/tvbox/中文/📡频道.txt",
                    "https://[2606:4700:4700::1111]/index", BASE + "/api?id=7&pg=2&keyword=电影",
                    BASE + "/epg?ch={name}&date={date}", BASE + "/a%20b/频道.json?lang=zh-CN",
                    BASE + "/parse?url=", BASE + "/items?design=1&author=abc"]:
            with self.subTest(url=url):
                self.assertTrue(public_url(url))

    def test_local_ambiguous_and_credentials(self):
        for host in ["localhost", "a.localhost", "box", "router.lan", "tv.local", "box.home.arpa",
                     "127.0.0.1", "10.1.1.1", "172.16.0.1", "192.168.1.1", "169.254.169.254",
                     "100.64.0.1", "127.1", "0x7f000001", "0.0.0.0", "[::1]", "[fe80::1]",
                     "[::ffff:127.0.0.1]", "user:pass@media.example", "media.example:65536"]:
            with self.subTest(host=host):
                self.assertFalse(public_url("http://" + host + "/api"))
        for value in [None, 1, {}, "/app", "file:///app", "http://[invalid", "https://bad host"]:
            self.assertFalse(public_url(value))

    def test_non_public_parameters(self):
        for q in ["token=a", "access_token=abc", "UserName=x", "%73ign=signature", "X-Amz-Credential=a",
                  "a=2;auth_key=123", "api-key=x", "x-api-key=y", "sessionId=x", "x-goog-signature=k", "headers={}",
                  "nested=http%3A%2F%2Flocalhost%2F", "value=Bearer%20abc", "keyPairId=q", "x=%0aCookie:y"]:
            with self.subTest(query=q):
                self.assertFalse(public_url(BASE + "/watch?" + q))
        self.assertFalse(public_url(BASE + "/live/alice/pass/100.ts"))

    def test_allowed_entry_types(self):
        self.assertTrue(public_entry(dict(LIVE, epg=BASE + "/guide?ch={name}&date={date}")))
        self.assertTrue(public_entry(dict(LIVE, name="📺|综艺")))
        self.assertTrue(public_entry(dict(key="vod", type=1, api=BASE + "/api", categories=["电影"], searchable=1)))
        self.assertTrue(public_entry(dict(type=1, name="解析", url=BASE + "/?url=", ext={"flag": ["a", "b"]})))
        site = dict(key="csp", type=3, api="csp_Demo", jar=BASE + "/plugin.jar;md5;" + "a" * 32)
        self.assertTrue(public_entry(dict(site, ext={"url": BASE + "/data.json"})))
        self.assertTrue(public_entry(dict(site, jar=BASE + "/plugin.jar;md5;" + BASE + "/checksum")))

    def test_buried_private_data_is_not_publishable(self):
        for updates in [dict(epg="http://localhost/guide"), dict(ua="Cookie: session=abc"),
                        dict(logo=BASE + "/image?sig=x"), dict(headers={"X-Token": "x"}),
                        dict(header={"User-Agent": "example"}), dict(cookie="x"), dict(account="abc"),
                        dict(ext={"siteUrl": "http://10.0.0.1/"}), dict(ext={"flag": [{"password": "x"}]}),
                        dict(ext={"header": {}}), dict(ext='{"token":"x"}'), dict(ext=BASE + "/?uid=1"),
                        dict(jar=BASE + "/p.jar;md5;http://localhost/hash"), dict(name="contact@example.com"),
                        dict(playUrl="http://u:p@media.example/play")]:
            with self.subTest(updates=updates):
                self.assertFalse(public_entry(dict(LIVE, **updates)))
