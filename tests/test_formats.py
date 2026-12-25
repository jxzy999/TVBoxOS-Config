import json
import unittest

from discovery.formats import Page, Video, parse


ROOT = "https://tv.example/"
BASE = ROOT + "shows/1"


def read(text):
    return parse(text.encode(), BASE)


class FormatTests(unittest.TestCase):
    def test_html(self):
        page = read("""
        <!doctype html><title>A &amp; B</title><base href="/catalog/">
        <link rel="alternate" type="application/rss+xml" href="feed"/>
        <video poster="cover.jpg"><source src="hd.mp4?quality=1&amp;lang=en#t=2">
          <source src="hd.mp4?quality=1&amp;lang=en"></video>
        <a href="https://other.example/list">More</a>
        <a href="https://other.example/list#page">Again</a>
        <a href="../stream.M3U8"><b>Live</b></a>
        <video src="//cdn.example/media" title="Part 2"></video>
        <picture><source src="image"/></picture>
        """)
        self.assertEqual(page, Page([
            Video("A & B", ROOT + "catalog/hd.mp4?quality=1&lang=en", ROOT + "catalog/cover.jpg"),
            Video("Live", ROOT + "stream.M3U8"),
            Video("Part 2", "https://cdn.example/media"),
        ], [ROOT + "catalog/feed", "https://other.example/list"], "html"))

    def test_html_ignores_non_web_and_assets(self):
        page = read("""<a href="#details">Details</a><a href="javascript:void(0)">JS</a>
            <video src="data:video/mp4;base64,dummy"></video>
            <a href="http://[broken">bad</a><a href="/style.css?version=1">css</a>
            <a href="http://user@x.test/vid.mp4">user</a><a href="http://x.test:bad">port</a>
            <a href="a.png">image</a><iframe src="/watch"></iframe>""")
        self.assertEqual(page, Page([], [ROOT + "watch"], "html"))

    def test_structured_data(self):
        obj = {"@graph": [{"@type": "Organization"}, {"@type": ["VideoObject", "CreativeWork"],
                "thumbnailUrl": ["/1.webp"], "name": "Test", "description": "Short",
                "genre": ["Sport"], "contentUrl": "/clip", "embedUrl": "/embed"}]}
        page = read(f"""<script type="application/ld+json">[bad]</script>
            <script type="application/ld+json">{json.dumps(obj)}</script>""")
        self.assertEqual(page, Page([Video("Test", ROOT + "clip", ROOT + "1.webp", "Sport", "Short")],
                                    [ROOT + "embed"], "html"))
        self.assertEqual(read(json.dumps(obj)).format, "jsonld")

    def test_rss(self):
        page = read("""<?xml version="1.0" encoding="utf-8"?>
            <rss xmlns:media="http://search.yahoo.com/mrss/"><channel><item>
              <title>新闻</title><description>每日简报</description><category>每日</category>
              <link>/show</link><enclosure url="/hls" type="application/vnd.apple.mpegurl"/>
              <media:group><media:content url="/vod" medium="video"/>
                <media:thumbnail url="/thumb.jpg"/></media:group>
            </item></channel></rss>""")
        self.assertEqual(page, Page([Video("新闻", ROOT + path, ROOT + "thumb.jpg", "每日", "每日简报")
                                    for path in ("hls", "vod")], [ROOT + "show"], "rss"))

    def test_atom(self):
        page = read("""<feed xmlns="http://www.w3.org/2005/Atom">
          <link rel="next" href="?page=2"/><entry><title>Run</title><category term="sports"/>
          <link rel="enclosure" href="/m" type="video/mp4"/><summary>Race</summary>
          <link href="/x"/><link rel="enclosure" href="/a" type="audio/mp3"/></entry></feed>""")
        self.assertEqual(page, Page([Video("Run", ROOT + "m", "", "sports", "Race")],
                                    [BASE + "?page=2", ROOT + "x"], "atom"))

    def test_json_feed(self):
        doc = {"version": "https://jsonfeed.org/version/1.1", "next_url": "/p2", "items": [
            None, {"title": "Talk", "tags": ["tech"], "image": "/cover.jpg", "url": "/episode",
                   "attachments": [{"mime_type": "video/mp4", "url": "watch"}, None]}]}
        self.assertEqual(read(json.dumps(doc)),
                         Page([Video("Talk", ROOT + "shows/watch", ROOT + "cover.jpg", "tech")],
                              [ROOT + "episode", ROOT + "p2"], "jsonfeed"))

    def test_peertube_prefers_one_adaptive_playlist(self):
        obj = {
            "name": "比赛", "thumbnailPath": "/thumb.jpg", "description": "决赛",
            "category": {"id": 5, "label": "体育"}, "privacy": {"id": 1},
            "files": [{"fileUrl": "/video.mp4"}],
            "streamingPlaylists": [
                None, {"playlistUrl": "javascript:noop"},
                {"playlistUrl": "/adaptive.m3u8?v=2", "files": [{"fileUrl": "/720.mp4"}]},
                {"playlistUrl": "/other.m3u8"},
            ],
        }
        page = parse(json.dumps(obj).encode(), ROOT + "api/v1/videos/demo")
        self.assertEqual(page, Page([
            Video("比赛", ROOT + "adaptive.m3u8?v=2", ROOT + "thumb.jpg", "体育", "决赛")
        ], [], "peertube"))

    def test_peertube_progressive_fallback(self):
        obj = {"name": "Test", "uuid": "demo", "previewPath": "/cover.jpg",
               "files": [None, {"fileUrl": "/audio.mp4", "resolution": {"id": 0}},
                         {"fileUrl": "/medium.mp4", "resolution": {"id": 480}},
                         {"fileUrl": "/high.mp4", "resolution": {"id": 1080}},
                         {"fileUrl": "/low.mp4", "resolution": {"id": 240}}]}
        self.assertEqual(read(json.dumps(obj)),
                         Page([Video("Test", ROOT + "high.mp4", ROOT + "cover.jpg")], [], "peertube"))

    def test_peertube_no_public_media(self):
        media = [{"fileUrl": "/demo.mp4"}]
        cases = [
            {"files": [], "streamingPlaylists": [{}]},
            {"files": [{"torrentUrl": "/demo.torrent", "magnetUri": "magnet:demo"}]},
            {"files": media, "privacy": {"id": 3}},
            {"files": media, "requiresPassword": True},
            {"files": 9, "streamingPlaylists": [True, {}, {"files": "not a list"}]},
        ]
        for fields in cases:
            with self.subTest(fields=fields):
                page = read(json.dumps({"name": "Test", "uuid": "demo", **fields}))
                self.assertEqual(page, Page([], [], "peertube"))

    def test_sitemaps(self):
        self.assertEqual(read("<sitemapindex><sitemap><loc>/one.xml</loc></sitemap></sitemapindex>"),
                         Page([], [ROOT + "one.xml"], "sitemap"))
        page = read("""<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"
            xmlns:v="http://www.google.com/schemas/sitemap-video/1.1"><url>
            <loc>/detail</loc><v:video><v:title>X</v:title><v:thumbnail_loc>c.jpg</v:thumbnail_loc>
            <v:content_loc>/v</v:content_loc><v:category>news</v:category>
            <v:description>Demo</v:description></v:video></url></urlset>""")
        self.assertEqual(page, Page([Video("X", ROOT + "v", ROOT + "shows/c.jpg", "news", "Demo")],
                                    [ROOT + "detail"], "sitemap"))

    def test_unknown_and_malformed(self):
        for doc in ("", "not a feed", "{invalid", "<rss>", '{"unrelated":42}', "<doc/>",
                    '<!DOCTYPE rss [<!ENTITY x "example">]><rss><item>&x;</item></rss>'):
            with self.subTest(doc=doc):
                self.assertEqual(read(doc), Page([], [], "unknown"))

    def test_charset(self):
        page = parse('<title>测试</title><video src="a.mp4">'.encode("gb18030"),
                     BASE, "text/html; charset=gb18030")
        self.assertEqual(page.videos[0].title, "测试")

    def test_invalid_charset_or_declaration(self):
        for charset in ("not-a-codec", "unicode_escape", "cp999999", "base64"):
            with self.subTest(charset=charset):
                page = parse('<video title="中文" src="a.mp4">'.encode(), BASE, "charset=" + charset)
                self.assertEqual(page.videos[0].title, "中文")
        self.assertEqual(read('<?xml version="1.0" encoding="??"><rss>'), Page([], [], "unknown"))
        self.assertEqual(read("[" * 2000 + "]" * 2000), Page([], [], "unknown"))
