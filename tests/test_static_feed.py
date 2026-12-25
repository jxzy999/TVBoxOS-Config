import json
import unittest
from unittest.mock import patch

from discovery.catalog import stable_id
from discovery.server import listing
from discovery.static_feed import check_change, encode, render
from player.py_discovery import Spider

REPO = "example/media"
BASE = "https://raw.githubusercontent.com/example/media/publish/"
ORIGIN = "https://media.example"


def video(name):
    url = ORIGIN + "/" + name + ".mp4"
    return dict(id=stable_id(url), source=ORIGIN + "/source.html", url=url, title=name,
                category="自然", description="private note", cover="", checked=42)


def line(name):
    entry = ORIGIN + "/" + name
    doc = dict(sites=[dict(key="one", type=1, api=ORIGIN + "/api")], lives=[], parses=[])
    return dict(root=ORIGIN, entry=entry, url=entry, name=name, config=doc)


class StaticFeedTest(unittest.TestCase):
    def test_merged_and_individual_lines_have_resolvable_urls(self):
        records = [line("one"), line("two")]
        files, stats = render(REPO, [], records)
        self.assertEqual((2, 1, 0), (stats["lines"], stats["sites"], stats["videos"]))
        self.assertEqual(files["sites.json"], files["config.json"])
        index = json.loads(files["duo.json"])["urls"]
        self.assertEqual(BASE + "config.json", index[0]["url"])
        self.assertEqual(["合并配置", "one", "two"], [row["name"] for row in index])
        for row in index:
            self.assertTrue(row["url"].startswith(BASE))
            self.assertEqual(files["config.json"], files[row["url"][len(BASE):]])
        self.assertEqual(5, len(files))
        records[0]["url"] = ORIGIN + "/redirect"
        self.assertEqual(files, render(REPO, [], records)[0])

    def test_static_discovery_sorted_playlist_without_remote_code(self):
        items = [dict(video("b"), category='山"河', title='自然,#影像'), video("a")]
        files, stats = render(REPO, items, [])
        self.assertEqual(files, render(REPO, items[::-1], [])[0])
        self.assertEqual((0, 1, 2), (stats["sites"], stats["lives"], stats["videos"]))
        self.assertEqual(BASE + "discovery.m3u", json.loads(files["config.json"])["lives"][0]["url"])
        playlist = files["discovery.m3u"].decode().splitlines()
        self.assertEqual("#EXTM3U", playlist[0])
        self.assertEqual(5, len(playlist))
        self.assertIn('#EXTINF:-1 group-title="山”河",自然，＃影像', playlist)
        self.assertIn(ORIGIN + "/b.mp4", playlist)
        for secret in (b"/api/all", b".py", b"private note", b"source.html", b"checked"):
            self.assertNotIn(secret, b"".join(files.values()))

    def test_static_catalog_round_trip_through_x3_adapter(self):
        item = video("sample")
        files, _ = render(REPO, [item], [], "b" * 40)
        site = json.loads(files["config.json"])["sites"][0]
        self.assertIn("/" + "b" * 40 + "/player/py_discovery.py", site["api"])
        self.assertEqual(BASE + "catalog.json", site["ext"])
        spider = Spider()
        with patch("player.py_discovery._catalog", return_value=json.loads(files["catalog.json"])["list"]):
            spider.init(site["ext"])
        key = spider.searchContent("sample", False)["list"][0]["vod_id"]
        self.assertEqual("播放$" + key, spider.detailContent([key])["list"][0]["vod_play_url"])
        self.assertEqual(item["url"], spider.playerContent("直连", key, [])["url"])
        self.assertEqual("数据列表", listing([item], {"ids": key})["msg"])

    def test_secrets_and_unusable_paths_do_not_enter_any_file(self):
        private = "http://192.168.1.1"
        signed = ORIGIN + "/link.mp4?token=private"
        blocked = dict(line("private"), chain=[signed])
        good = line("good")
        good["config"]["sites"].append(dict(key="signed", api=signed, type=1))
        good["config"]["flags"] = [signed, "public"]
        bad = [dict(video("bad"), url=url) for url in [private, signed, ORIGIN + "/bad$.mp4",
                                                       ORIGIN + "/not-media.txt"]]
        files, stats = render(REPO, bad + [dict(video("good"), cover=private)], [blocked, good])
        self.assertEqual((1, 4), (stats["excluded_lines"], stats["excluded_videos"]))
        for secret in (b"192.168.", b"token", b"bad", b"private", b"signed"):
            self.assertNotIn(secret, b"".join(files.values()))

    def test_no_empty_or_moving_code_target(self):
        with self.assertRaises(ValueError):
            render(REPO, [], [])
        with self.assertRaises(ValueError):
            render(REPO, [video("a")], [], "main")
        with self.assertRaises(ValueError):
            render("example/../repo", [video("a")], [])

    def test_previous_release_guards(self):
        one = encode(dict(sites=[], lives=[{"url": ORIGIN}]))
        check_change(None, one)
        check_change(encode(dict(sites=[], lives=[{}, {}])), one)
        for old in (dict(sites=[{}], lives=[]), dict(sites=[], lives=[{}, {}, {}]),
                    dict(sites=[], lives=[{"url": BASE + "discovery.m3u"}])):
            with self.assertRaises(ValueError):
                check_change(encode(old), one)
