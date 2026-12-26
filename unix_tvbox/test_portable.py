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
