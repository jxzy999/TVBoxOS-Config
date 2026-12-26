"""Only local inputs. No project dependency files or live URLs required."""

import ast
import json
import unittest
from pathlib import Path
from unittest.mock import Mock

from player import py_universal as plugin

from . import browser_video, portable, sandbox, universal
from .http import Failure
from .test_media import BASE, fixtures

ROOT = "https://example.org"
LIST = b'<a href="/detail/8"><img alt="Nature"></a><a href="https://other.example.org/detail/9">Elsewhere</a>'
DETAIL = b'<title>Nature</title><a href="/play/8/12">Clip</a><a href="/play/9/1">Different item</a>'
DYNAMIC = b'<title>Nature</title><video id="v"></video><script>setTimeout(()=>document.querySelector("video").src="/clip.mp4",80)</script>'


def rule(play="webview"):
    return portable.create(
        ROOT,
        category=[("Science", "/nature")],
        item="/detail/{id}",
        detail="/play/{id}/{episode}",
        search="/search?q={word}",
        play=play,
        media=[] if play == "webview" else [ROOT],
    )


class Portable(unittest.TestCase):
    def test_python38_and_explicit_approval(self):
        ast.parse(Path(plugin.__file__).read_text(), feature_version=(3, 8))
        with self.assertRaises(ValueError):
            plugin.Spider().init(json.dumps(rule()))
        for field in ("native", "javascript", "dll", "webview"):
            spec = rule()
            spec["operations"][field] = "load"
            with self.assertRaises(ValueError):
                portable.validate(spec)
        for url in (
            "https://localhost/",
            "http://example.org",
            "https://127.0.0.1",
            "https://example.org/a?key=value",
        ):
            with self.assertRaises(ValueError):
                plugin.validate(dict(rule(), origin=url))
        with self.assertRaises(ValueError):
            universal.validate(rule())
        item = portable.draft(rule(), "Fixture")
        self.assertEqual(portable.read(item), rule())
        with self.assertRaises(ValueError):
            portable.read(dict(item, api="third-party.py"))
        self.assertEqual(plugin.digest(rule()), universal.fingerprint(rule()))

    def test_direct_and_browser_paths(self):
        for mode in ("webview", "video", "jsonld.free"):
            page = b'<video><source src="/clip.mp4"></video>'
            if mode == "jsonld.free":
                doc = {
                    "@id": ROOT + "/play/8/12",
                    "title": "Nature",
                    "data": {
                        "VideoObject": [
                            {
                                "isAccessibleForFree": 1,
                                "isDeleted": 0,
                                "encodingFormat": "mp4",
                                "contentUrl": ROOT + "/clip.mp4",
                            }
                        ]
                    },
                }
                page = b'<script type="application/ld+json">' + json.dumps(doc).encode() + b"</script>"
            client = Mock()
            client.scoped.return_value = Mock(side_effect=[LIST, LIST, LIST, DETAIL, page])
            stages, answer = portable.probe(rule(mode), client, "Nature")
            self.assertEqual(stages["home"]["count"], 1)
            self.assertEqual(stages["search"]["matched"], 1)
            self.assertEqual(stages["episode"]["count"], 1)
            self.assertEqual(answer["parse"], int(mode == "webview"))
            self.assertEqual(answer["url"], ROOT + ("/play/8/12" if mode == "webview" else "/clip.mp4"))
            self.assertEqual(client.scoped.return_value.call_count, 4 if mode == "webview" else 5)

    def test_multi_line_episode_identity_and_recommendation_filter(self):
        spec = rule()
        spec["operations"].update(
            detail="/vodplay/{id}-{line}-{episode}.html", search="/vodsearch/---.html?wd={word}"
        )
        listing = LIST + b'<a href="/detail/9" title="Related"></a>'
        data = b'<title>Nature</title><a href="/vodplay/8-2-7.html">Part 7</a><a href="/vodplay/8-1-7.html">Part 7</a><a href="/vodplay/9-1-7.html">Other</a>'
        sp = plugin.Spider(Mock(side_effect=[listing, data]))
        sp.init(json.dumps(spec))
        rows = sp.searchContent("Nature", False)["list"]
        self.assertEqual(len(rows), 1)
        doc = sp.detailContent(["8"])["list"][0]
        self.assertEqual(doc["vod_play_from"], "x3_public_2$$$x3_public_1")
        self.assertEqual(doc["vod_play_url"], "Part 7$8_2_7$$$Part 7$8_1_7")
        with self.assertRaises(ValueError):
            sp.playerContent("x3_public_1", "8_2_7", [])
        self.assertEqual(sp.playerContent("x3_public_2", "8_2_7", [])["url"], ROOT + "/vodplay/8-2-7.html")
        fake = Mock()
        fake.scoped.return_value = Mock(side_effect=[listing, listing, listing, data])
        stages, res = portable.probe(spec, fake, "Nature", listing_source="category")
        self.assertEqual(stages["detail"]["groups"], 2)
        self.assertEqual(stages["episode"]["count"], 2)
        self.assertTrue(res["url"].endswith("/vodplay/8-2-7.html"))
        for path in ["/../x.html?wd={word}", "//other/?wd={word}", "/x.html?wd={word}&token=unwanted"]:
            spec["operations"]["search"] = path
            with self.assertRaises(ValueError):
                portable.validate(spec)

    def test_parallel_tabs_respect_site_exclusions_and_duplicate_lines(self):
        spec = rule()
        spec["operations"].update(
            detail="/play/{id}-{line}-{episode}.html", tabs={"layout": "parallel", "exclude": ["4K"]}
        )
        headings = b'<span class="source-item-label">HD</span><span class="source-item-label">4k</span><span class="source-item-label">Backup</span>'
        links = b"".join(
            b'<div class="episode-list"><a href="/play/8-5-%d.html">Clip</a></div>' % n for n in (1, 2, 3)
        )
        other = b'<a href="/play/8-5-2.html">Play now</a>'
        sp = plugin.Spider(
            Mock(
                side_effect=[
                    LIST,
                    b"<title>Title</title>" + headings + other + links,
                    b"<title>Title</title>" + headings + links + links,
                ]
            )
        )
        sp.init(json.dumps(spec))
        sp.homeContent(False)
        item = sp.detailContent(["8"])["list"][0]
        self.assertEqual(item["vod_play_from"], "x3_public_5_1$$$x3_public_5_3")
        self.assertNotIn("8_5_2", item["vod_play_url"])
        self.assertTrue(sp.playerContent("x3_public_5_3", "8_5_3_3", [])["url"].endswith("-3.html"))
        self.assertFalse(sp.detailContent(["8"])["list"][0]["vod_play_url"])
        with self.assertRaises(ValueError):
            sp.playerContent("x3_public_5_3", "8_5_3_3", [])
        spec["operations"]["tabs"]["exclude"] = []
        with self.assertRaises(ValueError):
            portable.validate(spec)

    def test_disabled_and_unknown_ids(self):
        s = plugin.Spider(Mock(return_value=LIST))
        spec = rule()
        spec["operations"]["search"] = "disabled"
        s.init(json.dumps(spec))
        self.assertEqual(s.searchContent("x", False)["list"], [])
        s._reader.assert_not_called()
        with self.assertRaises(ValueError):
            s.playerContent("x3_public", "8_12", [])
        with self.assertRaises(ValueError):
            s.detailContent(["8"])
        s.homeContent(False)
        s.destroy()
        with self.assertRaises(ValueError):
            s.detailContent(["8"])

    def test_private_and_unavailable_streams(self):
        for stream in (
            "http://test.invalid/a.ts",
            "//other.example.org/a.mp4",
            "/a.mp4?token=x",
            "/login/a.mp4",
            "/x/../a.mp4",
            "/song.mp4",
            "/archive.avi",
        ):
            self.assertFalse(plugin._stream(stream, ROOT, [ROOT]))
        for flag in (0, False, None):
            doc = {
                "@id": ROOT,
                "title": "Catalog",
                "data": {
                    "VideoObject": [
                        {
                            "isAccessibleForFree": flag,
                            "isDeleted": 0,
                            "encodingFormat": "mp4",
                            "contentUrl": ROOT + "/clip.mp4",
                        }
                    ]
                },
            }
            p = plugin._Page(b'<script type="application/ld+json">' + json.dumps(doc).encode() + b"</script>")
            self.assertFalse(list(p.free(ROOT)))
        with self.assertRaises(Failure):
            browser_video.resolve("http://localhost:444/video", LIST, [ROOT])

    def test_dynamic_video_then_actual_render(self):
        try:
            browser_video._command()
        except Failure:
            self.skipTest("Optional Linux playback dependencies are missing")
        client = Mock()
        client.scoped.return_value = Mock(side_effect=[LIST, LIST, LIST, DETAIL])
        with sandbox.reap_children():
            _, answer = portable.probe(rule(), client, "Nature")
            links = browser_video.resolve(answer["url"], DYNAMIC, [ROOT])
            self.assertEqual(links, [ROOT + "/clip.mp4"])
            video = fixtures()[BASE + "clip"]
            result = browser_video.render(video, 2)
        self.assertEqual(result["status"], "RENDERED")
        self.assertGreater(result["rendered"], 3)
        self.assertGreater(result["movement"], 1)


if __name__ == "__main__":
    unittest.main()
