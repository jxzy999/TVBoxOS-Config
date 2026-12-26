import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from audit_tools.stage import sha

from . import browser_video, http, media, sandbox, sources, watch
from .test_media import BASE, fixtures


class WatchTest(unittest.TestCase):
    def test_offline_from_config_to_hls_display(self):
        try:
            browser_video._command()
        except http.Failure:
            self.skipTest("Optional Chromium dependencies are missing")
        config = dict(sites=[dict(key="test", name="Fixture", type=1, api=BASE + "cms")])
        doc = {
            "class": [{"type_id": "1", "type_name": "测试"}],
            "list": [
                dict(
                    vod_id="8",
                    vod_name="Test",
                    type_name="测试",
                    vod_play_from="hls",
                    vod_play_url="1$" + BASE + "play.m3u8",
                )
            ],
        }
        with tempfile.TemporaryDirectory() as tmp, sandbox.reap_children():
            cache = Path(tmp)
            (cache / "config.json").write_text(json.dumps(config))
            f = fixtures()
            data = json.dumps(doc).encode()
            f[BASE + "cms"] = f[BASE + "cms?ac=detail&ids=8"] = data
            f[BASE + "play.m3u8"] = f[BASE + "master"]
            for url, body in f.items():
                (cache / (sha(url.encode()) + ".bin")).write_bytes(body)
            client = http.Fixtures(cache)
            records, _ = sources.load(cache / "config.json", client)
            source = watch.select(records, "test")
            self.assertEqual(watch.select(records, "L01-S001"), source)
            self.assertEqual(watch.play(source, client, item=2)["status"], "NO_ITEM")
            event = watch.play(source, client, seconds=2)
        self.assertEqual(event["status"], "RENDERED", event)
        self.assertGreater(event["stages"]["play"]["movement"], 1)
        self.assertNotIn(BASE, json.dumps(event))

    def test_black_and_static_dont_count(self):
        try:
            browser_video._command()
        except http.Failure:
            self.skipTest("Optional Chromium dependencies are missing")
        with sandbox.reap_children():
            for color, status in (("black", "BLACK_FRAMES"), ("gray", "STATIC_FRAMES")):
                sample = subprocess.run(
                    [
                        "ffmpeg",
                        "-nostdin",
                        "-v",
                        "error",
                        "-f",
                        "lavfi",
                        "-i",
                        "color=c=" + color + ":s=160x90:d=2:r=24",
                        "-an",
                        "-c:v",
                        "libx264",
                        "-threads",
                        "1",
                        "-movflags",
                        "frag_keyframe+empty_moov",
                        "-f",
                        "mp4",
                        "pipe:1",
                    ],
                    check=True,
                    capture_output=True,
                    timeout=15,
                ).stdout
                self.assertEqual(browser_video.render(sample, 1)["status"], status)

    def test_unsafe_targets_do_not_play(self):
        client = type("Reader", (), {"online": True})()
        with self.assertRaises(http.Failure) as ctx:
            watch.display(BASE + "video.mp4", client, seconds=3)
        self.assertEqual(ctx.exception.status, "MEDIA_ORIGIN_REQUIRED")
        with patch.object(media, "_tool") as tool:
            with self.assertRaises(media._Stop):
                media.preview(BASE + "x.mp4?auth=1", lambda *a: None)
            tool.assert_not_called()
        blocked = sources.Source("L01-S001", "sites", dict(type=3, api="third_party.py"), "f" * 64)
        self.assertEqual(watch.play(blocked, client)["status"], "ADAPTER_REQUIRED")
        with self.assertRaises(http.Failure):
            watch.select([blocked, blocked], blocked.id)


if __name__ == "__main__":
    unittest.main()
