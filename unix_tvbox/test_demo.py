"""Exercise generated response files without starting a network server."""

import hashlib
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from unix_tvbox import cms, demo, media


class DemoTests(unittest.TestCase):
    def test_refuse_existing_config(self):
        with tempfile.TemporaryDirectory() as folder:
            config = Path(folder) / "config.json"
            config.write_bytes(b"existing")
            with self.assertRaises(FileExistsError):
                demo.generate(folder)
            self.assertEqual(config.read_bytes(), b"existing")

    @unittest.skipUnless(
        all(shutil.which(x) for x in ("ffmpeg", "ffprobe", "bwrap", "prlimit")),
        "Requires FFmpeg 7+, bubblewrap and prlimit",
    )
    def test_offline_catalogues_to_moving_h264_video(self):
        with tempfile.TemporaryDirectory() as folder:
            config = json.loads(demo.generate(folder).read_bytes())
            replies = Path(folder) / "replies"
            seen = set()

            def fetch(url, limit=2 * 1024 * 1024):
                self.assertTrue(url.startswith("https://demo.tvbox.invalid/"))
                path = replies / (hashlib.sha256(url.encode()).hexdigest() + ".bin")
                data = path.read_bytes()
                self.assertLessEqual(len(data), limit)
                seen.add(path)
                return data

            self.assertEqual([s["type"] for s in config["sites"]], [0, 1, 4])
            for site in config["sites"]:
                stages, urls = cms.probe(site, fetch, "自然")
                self.assertEqual(list(stages), ["home", "category", "search", "detail", "resolve"])
                self.assertTrue(all(s["status"] == "OK" for s in stages.values()), stages)
                self.assertEqual(urls, [demo.STREAM])
                self.assertEqual(stages["detail"]["episodes"], 1)
                self.assertEqual(stages["resolve"]["direct"], 1)

            result = media.check(demo.STREAM, fetch, seconds=6, decode=True)
            self.assertEqual(result["manifest"]["count"], 3)
            self.assertEqual(result["manifest"]["variants"], 1)
            play = result["play"]
            self.assertEqual(play["status"], "OK")
            self.assertTrue(play["ptsAdvanced"])
            self.assertEqual((play["width"], play["height"], play["fps"]), (320, 180, 24))
            self.assertEqual((play["frames"], play["distinctFrames"]), (144, 144))
            self.assertEqual(seen, set(replies.iterdir()))
            streams = subprocess.run(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-show_entries",
                    "stream=codec_name",
                    "-of",
                    "json",
                    "-f",
                    "mpegts",
                    "-i",
                    "pipe:0",
                ],
                input=fetch(demo.ROOT + "video/part0.ts"),
                capture_output=True,
                check=True,
                timeout=10,
            )
            self.assertEqual(json.loads(streams.stdout)["streams"], [{"codec_name": "h264"}])


if __name__ == "__main__":
    unittest.main()
