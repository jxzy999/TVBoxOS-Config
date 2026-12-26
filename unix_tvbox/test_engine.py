"""End-to-end Unix CLI, report and cache regressions. No site or DNS access."""

import csv
import hashlib
import io
import json
import shutil
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from unix_tvbox import demo
from unix_tvbox.__main__ import cli
from unix_tvbox.http import Client, Failure


def table(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def records(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


class EngineTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out = self.root / "out"
        self.replies = self.root / "replies"
        for target in ("socket.getaddrinfo", "socket.socket.connect"):
            guard = patch(target, side_effect=AssertionError("unexpected network access"))
            guard.start()
            self.addCleanup(guard.stop)

    def run_cli(self, config, *flags, expected=0):
        with redirect_stdout(io.StringIO()):
            rc = cli([str(config), "--out", str(self.out), "--workers", "4", *flags])
        self.assertEqual(rc, expected)
        summary = json.loads((self.out / "summary.json").read_bytes())
        self.assertFalse(summary["online"])
        rows = records(self.out / "evidence.jsonl")
        self.assertEqual(summary["entries"], len(rows))
        self.assertCountEqual(rows, records(self.out / "completion-order.jsonl"))
        entries = table(self.out / "全部条目.csv")
        self.assertEqual([v["编号"] for v in entries], [r["id"] for r in rows])
        self.assertEqual([v["配置指纹"] for v in entries], [r["hash"] for r in rows])
        self.assertIn("离线", (self.out / "复核报告.html").read_text())
        for path in self.out.iterdir():
            exported = path.read_text(encoding="utf-8-sig")
            for private in ("tvbox.invalid", "pan.baidu.com", "pan.quark.cn", "PRIVATE_MARKER"):
                self.assertNotIn(private, exported, path.name)
        return summary, rows

    @unittest.skipUnless(shutil.which("ffmpeg"), "requires FFmpeg with libx264")
    def test_single_demo_checks_manifests_without_decoding(self):
        config = demo.generate(self.root)
        summary, rows = self.run_cli(config, "--fixtures", str(self.replies))
        self.assertEqual(summary["outcomes"], {"清单可读": 3})
        self.assertEqual([r["id"] for r in rows], ["L01-S001", "L01-S002", "L01-S003"])
        for row in rows:
            for stage in ("home", "category", "search", "detail", "resolve", "manifest"):
                self.assertEqual(row["stages"][stage]["status"], "OK")
            self.assertEqual(row["stages"]["play"]["status"], "NOT_REQUESTED")

    @unittest.skipUnless(
        all(shutil.which(x) for x in ("ffmpeg", "ffprobe", "bwrap", "prlimit")),
        "requires FFmpeg and the Linux decoder sandbox",
    )
    def test_demo_index_decodes_local_and_nested_fixture_lines(self):
        config = demo.generate(self.root)
        mirror = demo.ROOT + "folder/"
        for name, data in (
            ("index.json", b'{"urls":["child.json"]}'),
            ("child.json", config.read_bytes()),
        ):
            key = hashlib.sha256((mirror + name).encode()).hexdigest()
            (self.replies / (key + ".bin")).write_bytes(data)
        index = self.root / "index.jsonc"
        index.write_text(
            "// local and captured remote lines\n"
            + json.dumps({"urls": ["config.json", {"url": mirror + "index.json"}]})
        )
        summary, rows = self.run_cli(index, "--fixtures", str(self.replies), "--decode", "--seconds", "2")
        self.assertEqual(summary["readableLines"], 2)
        self.assertEqual(summary["outcomes"], {"样本已出画": 6})
        self.assertEqual([r["hash"] for r in rows[:3]], [r["hash"] for r in rows[3:]])
        self.assertEqual(len({r["id"] for r in rows}), 6)
        for row in rows:
            play = row["stages"]["play"]
            self.assertEqual((play["width"], play["height"], play["fps"]), (320, 180, 24))
            self.assertEqual((play["frames"], play["distinctFrames"]), (48, 48))
            self.assertTrue(play["ptsAdvanced"])

    def test_mixed_lines_exclude_drives_and_preserve_invalid_entries(self):
        (self.root / "bad.json").write_text('{"sites":{}}')
        (self.root / "mixed.json").write_text(
            json.dumps(
                {
                    "sites": [
                        {"type": 1, "name": "夸克网盘", "api": demo.ROOT + "PRIVATE_MARKER"},
                        {
                            "type": 3,
                            "api": "csp_BaiduPan",
                            "ext": "https://pan.baidu.com/s/PRIVATE_MARKER",
                        },
                        None,
                        {"type": 3, "name": "=2+3", "api": []},
                        {"type": 3, "name": demo.ROOT + "PRIVATE_MARKER", "api": "csp_Other"},
                        {"type": 3, "name": {}, "api": "csp_Other"},
                    ],
                    "lives": [{"channels": [{"name": "新闻", "urls": [demo.STREAM]}]}],
                    "parses": [None],
                }
            )
        )
        index = self.root / "index.json"
        index.write_text(
            json.dumps(
                {
                    "urls": [
                        None,
                        "bad.json",
                        "https://pan.quark.cn/s/PRIVATE_MARKER",
                        demo.ROOT + "missing.json",
                        "mixed.json",
                    ]
                }
            )
        )
        summary, rows = self.run_cli(index)
        self.assertEqual(
            [line["状态"] for line in table(self.out / "仓库.csv")],
            ["INVALID_URL", "INVALID_CONFIG", "DRIVE", "OFFLINE_MISS", "json"],
        )
        self.assertEqual(summary["kinds"], {"网盘单列": 2, "点播": 4, "直播": 1, "解析器": 1})
        self.assertEqual(summary["adapterErrors"], {})
        self.assertEqual(summary["transport"].get("requests", 0), 0)
        for row in rows[:2]:
            self.assertTrue(row["excluded"])
            self.assertEqual(row["stages"], {})
        self.assertEqual(rows[2]["stages"]["home"]["status"], "UNSUPPORTED")
        self.assertEqual(rows[3]["stages"]["home"]["status"], "INVALID_API")
        self.assertEqual(table(self.out / "全部条目.csv")[3]["名称"], "'=2+3")
        self.assertEqual(rows[4]["name"], "已隐藏")
        self.assertEqual(rows[5]["name"], "")
        self.assertEqual(rows[5]["stages"]["home"]["status"], "PLUGIN_REQUIRED")
        self.assertEqual(rows[6]["stages"]["home"]["count"], 1)
        self.assertEqual(table(self.out / "直播频道.csv")[0]["来源"], rows[6]["id"])
        self.assertEqual(rows[7]["stages"]["resolve"]["status"], "UNSUPPORTED")

    def test_adapter_exception_still_exports_other_rows(self):
        config = self.root / "config.json"
        config.write_text('{"sites":[{}],"parses":[{}]}')
        with patch("unix_tvbox.engine.on_site", side_effect=ValueError("PRIVATE_MARKER")):
            summary, rows = self.run_cli(config, expected=1)
        self.assertEqual(summary["adapterErrors"], {"ADAPTER_ValueError": 1})
        self.assertEqual(rows[0]["error"], "ADAPTER_ValueError")
        self.assertEqual(rows[1]["id"], "L01-P001")
        self.assertNotIn("error", rows[1])

    def test_invalid_config_and_existing_output_are_not_written(self):
        config = self.root / "config.json"
        config.write_text('{"sites":"wrong"}')
        with self.assertRaises(ValueError):
            cli([str(config), "--out", str(self.out)])
        self.assertFalse(self.out.exists())
        self.out.mkdir()
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as exit_code:
            cli([str(config), "--out", str(self.out)])
        self.assertEqual(exit_code.exception.code, 2)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_concurrent_duplicate_requests_and_offline_cache_replay(self):
        cache = self.root / "cache"
        url = demo.ROOT + "captured.json"
        data = b'{"sites":[{"type":3,"api":"csp_Other"}]}'
        transport = Mock(return_value=(200, {}, data))
        client = Client(cache, online=True, transport=transport, dns=Mock(), delay=0)
        barrier = threading.Barrier(8, timeout=5)

        def replay(_):
            barrier.wait()
            return client.get(url)

        with ThreadPoolExecutor(max_workers=8) as pool:
            self.assertEqual(list(pool.map(replay, range(8))), [data] * 8)
        transport.assert_called_once()
        self.assertEqual(client.stats["cacheHits"], 7)
        index = self.root / "index.json"
        index.write_text(json.dumps({"urls": [url, url]}))
        summary, rows = self.run_cli(index, "--http-cache", str(cache))
        self.assertEqual(summary["transport"], {"cacheHits": 2})
        self.assertEqual([r["id"] for r in rows], ["L01-S001", "L02-S001"])
        self.assertEqual(rows[0]["hash"], rows[1]["hash"])
        next(cache.glob("*.bin")).write_bytes(b"changed")
        with self.assertRaisesRegex(Failure, "CACHE_CHANGED"):
            Client(cache).get(url)

    def test_replay_keeps_errors_and_stops_requests_after_rate_limit(self):
        cache = self.root / "cache"
        url = demo.ROOT + "blocked.json"
        transport = Mock(return_value=(429, {}, b"PRIVATE_MARKER"))
        client = Client(cache, online=True, transport=transport, dns=Mock(), delay=0)
        with self.assertRaisesRegex(Failure, "HTTP_429"):
            client.get(url)
        with self.assertRaisesRegex(Failure, "HOST_STOPPED"):
            client.get(demo.ROOT + "other.json")
        transport.assert_called_once()
        self.assertEqual(list(cache.glob("*.bin")), [])
        index = self.root / "index.json"
        index.write_text(json.dumps({"urls": [url, url]}))
        summary, rows = self.run_cli(index, "--http-cache", str(cache), expected=1)
        self.assertEqual(rows, [])
        self.assertEqual(summary["readableLines"], 0)
        self.assertEqual([r["状态"] for r in table(self.out / "仓库.csv")], ["HTTP_429", "HTTP_429"])


if __name__ == "__main__":
    unittest.main()
