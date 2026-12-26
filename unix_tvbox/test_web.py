"""Offline public-template protocol tests. No network or snapshots required."""

import json
import unittest
from urllib.parse import quote

from unix_tvbox.web import probe

ROOT = "https://reviewed.example.org/"
SITE = {"type": 3, "api": "csp_XBPQ"}
PQ = {
    "主页url": ROOT,
    "分类": "电影$7#动漫$8",
    "分类url": "/list/{cateId}-{catePg}.html",
    "搜索url": "search?wd={wd}",
    "数组": '<div class="entry">&&</div>',
    "标题": 'title="&&"',
    "链接": 'href="&&"',
    "播放数组": "<ul>&&</ul>",
    "播放列表": "<li>&&</li>",
}
LIST = b'<div class="entry"><a href="../v/12.html" title="Test"></a></div>'
DETAIL = b"""<title>Test</title><ul>
<li><a href="../watch/1">One</a></li><li><a href="/stream/2.m3u8">Two</a></li>
<li><a href="/watch/1">Duplicate</a></li><li><a href="/hidden?token=1">Skip</a></li>
<li><a href="/download/4">Skip</a></li><li><a href="https://other.example.org/b.mp4">Skip</a></li>
<li><a href="javascript:void(0)">Skip</a></li></ul>"""


class WebTests(unittest.TestCase):
    def simulate(self, responses, *, site=SITE, rule=PQ, keyword="影片"):
        urls = []

        def fetch(url):
            urls.append(url)
            item = responses[len(urls) - 1]
            if isinstance(item, Exception):
                raise item
            return item

        stages, links = probe("L00-S001", site, rule, fetch, keyword)
        self.assertEqual(len(urls), len(responses))
        self.assertEqual(set(stages), {"home", "category", "search", "detail", "resolve"})
        for step in stages.values():
            self.assertRegex(step["status"], "^[A-Z0-9_]+$")
            self.assertTrue(all(type(v) is int for k, v in step.items() if k != "status"))
        return stages, links, urls

    def test_relative_pages_and_exact_templates(self):
        for api in ("csp_XBPQ", "csp_HBPQCAT"):
            with self.subTest(api=api):
                s, links, urls = self.simulate([LIST, LIST, LIST, DETAIL], site={"api": api})
                self.assertEqual(
                    urls,
                    [ROOT, ROOT + "list/7-1.html", ROOT + "search?wd=" + quote("影片"), ROOT + "v/12.html"],
                )
                self.assertTrue(all(step["status"] == "OK" for step in s.values()))
                self.assertEqual(s["detail"]["episodes"], 2)
                self.assertEqual(s["resolve"]["direct"], 1)
                self.assertEqual(links, [ROOT + "watch/1", ROOT + "stream/2.m3u8"])

    def test_no_redirects_no_script_execution(self):
        for data, status in (
            (b"<script>location.replace('/go')</script>", "REDIRECT_SCRIPT"),
            (b"<script>" + LIST + b"</script>", "EMPTY"),
            (b"<meta http-equiv='refresh' content='0'>", "REDIRECT_SCRIPT"),
            (b"<!--" + LIST + b"-->", "EMPTY"),
            (b"<a href='/v/42.html'>Test</a>", "EMPTY"),
        ):
            with self.subTest(status=status):
                s, links, urls = self.simulate([data], rule={**PQ, "首页": 0}, keyword="")
                self.assertEqual(len(urls), 1)
                self.assertEqual(s["category"]["status"], status)
                self.assertFalse(links)

    def test_cross_site_post_and_credentials_rejected(self):
        for template in (
            "//other.example.org/search?wd={wd}",
            "/search;post",
            "https://{wd}.example.org/",
            "/search?key={wd}",
            "{wd}",
        ):
            with self.subTest(pattern=template):
                rule = {
                    **PQ,
                    "分类url": ROOT + "list/{cateId}",
                    "搜索url": template,
                    "主页url": "https://other.example.org/",
                }
                s, links, urls = self.simulate([b"empty"], rule=rule)
                self.assertEqual(urls, [ROOT + "list/7"])
                self.assertIn(s["search"]["status"], {"RESTRICTED", "NO_TEMPLATE", "UNSUPPORTED_METHOD"})
                self.assertEqual(s["home"]["status"], "RESTRICTED")
                self.assertFalse(links)
        self.simulate([], rule={**PQ, "搜索url": "/search?wd={wd}&token=x"})
        self.simulate([], rule={**PQ, "请求头": "Cookie$secret"})
        self.simulate([], rule={**PQ, "分类": "音乐$1"})
        self.simulate([], site={**SITE, "name": "网盘"})

    def test_denied_challenge_and_title_mismatch(self):
        exc = OSError("private text")
        exc.status = "HTTP_403"
        for data, status in ((exc, "HTTP_403"), (b"<input type=password>", "CHALLENGE")):
            s, links, _ = self.simulate([data])
            self.assertEqual(s["home"]["status"], status)
            self.assertEqual(s["category"]["status"], "SKIPPED")
            self.assertFalse(links)
        s, links, _ = self.simulate([LIST, LIST, LIST, DETAIL.replace(b"Test", b"Other")])
        self.assertEqual(s["detail"]["status"], "DETAIL_MISMATCH")
        self.assertFalse(links)

    def test_xyq_jsonp_and_search_rules(self):
        site = {"api": "csp_XYQHiker"}
        rule = {
            "分类名称": "故事",
            "分类名称替换词": "3",
            "分类链接": ROOT + "category?id={cateId}&pg={catePg}",
            "分类列表数组规则": "data.items",
            "分类Json数据二次截取": "jsonp(&&);",
            "分类片单标题": "name",
            "分类片单链接": "video_id",
            "分类片单链接加前缀": "/play/",
            "搜索链接": "/search?q={wd}",
            "搜索列表数组规则": ".list-con&&.items",
            "搜索片单标题": ".title&&Text",
            "搜索片单链接": "a&&href",
            "选集链接": "mip-search-video&&video-src",
        }
        cat = "jsonp(" + json.dumps({"data": {"items": [{"name": "Test", "video_id": 2}]}}) + ");"
        search = (
            b'<div class="list-con"><div class="items">'
            b'<a href="/play/21"><span class="title">Test</span></a></div></div>'
        )
        detail = (
            b'<title>Test</title><body><div class="video">'
            b'<mip-search-video video-src="/vod/test.mp4"></mip-search-video></div></body>'
        )
        s, links, urls = self.simulate([LIST, cat.encode(), search, detail], site=site, rule=rule)
        self.assertEqual(s["home"]["status"], "NO_SELECTOR")
        self.assertEqual(s["category"]["count"], 1)
        self.assertEqual(s["search"]["count"], 1)
        self.assertEqual(urls[-1], ROOT + "play/2")
        self.assertEqual(links, [ROOT + "vod/test.mp4"])
        s, _, _ = self.simulate([LIST, b"alert(1);" + cat.encode()], site=site, rule=rule, keyword="")
        self.assertEqual(s["category"]["status"], "INVALID_DATA")

    def test_disabled_and_nonmatching_selector(self):
        s, links, urls = self.simulate(
            [LIST], rule={"分类url": ROOT + "{cateId}", "分类": "电影$1", "首页": 0}
        )
        self.assertEqual(s["home"]["status"], "DISABLED")
        self.assertEqual(s["category"]["status"], "NO_SELECTOR")
        self.assertEqual(s["search"]["status"], "NO_TEMPLATE")
        self.assertEqual(urls, [ROOT + "1"])
        self.assertFalse(links)


if __name__ == "__main__":
    unittest.main()
