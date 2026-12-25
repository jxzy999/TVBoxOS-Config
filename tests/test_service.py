"""Exercise the HTTP calls made by TVBox, including its second request for home details."""

import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from app import export
from discovery.catalog import Catalog
from discovery.crawl import Settings, sync
from discovery.demo import media, static
from discovery.network import Client
from discovery.server import config, listing, make_server


class ServiceTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.catalog = Catalog(directory.name, Client([], 0))
        self.routes = {
            "/seed": static('<title>第一节</title><video src="sample.mp4"></video>'
                            '<a href="https://another.invalid/test">外站</a>', "text/html"),
            "/sample.mp4": media(b"\0\0\0\x18ftypisom" + b"a" * 8192),
        }
        self.server = make_server("127.0.0.1", 0, "http://tv.example", self.catalog, self.routes)
        self.base = "http://127.0.0.1:" + str(self.server.server_port)
        self.catalog.client = Client([self.base], delay=0)
        self.settings = Settings("http://tv.example", [self.base], seeds=[self.base + "/seed"])
        thread = threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def get(self, path):
        with urlopen(self.base + path, timeout=2) as result:
            return json.load(result)

    def test_live_refresh_and_rollback(self):
        with self.assertRaises(HTTPError) as error:
            self.get("/config.json")
        self.assertEqual(error.exception.code, 503)
        first = sync(self.settings, self.catalog)
        self.assertEqual(first["verified"], 1)
        self.assertEqual(first["statuses"]["review"], 1)
        export(self.settings, self.catalog)
        config_on_disk = json.loads((Path(self.catalog.directory) / "config.json").read_text("utf-8"))
        self.assertEqual(config_on_disk, self.get("/config.json"))
        site = config_on_disk["sites"][0]
        self.assertEqual((site["type"], site["api"]), (1, "http://tv.example/api/all"))
        home = self.get("/api/all")
        category = home["class"][0]["type_id"]
        self.assertEqual(home["list"], self.get("/api/all?ac=detail&pg=1&t=" + category)["list"])
        entry = self.get("/api/all?" + urlencode({"wd": "第一节"}))["list"][0]
        detail = self.get("/api/all?ac=detail&ids=" + entry["vod_id"])["list"][0]
        self.assertEqual(entry, detail)
        self.assertEqual(detail["vod_play_url"], "播放$" + self.base + "/sample.mp4")
        with urlopen(Request(self.base + "/sample.mp4", headers={"Range": "bytes=4-7"})) as body:
            self.assertEqual((body.status, body.read()), (206, b"ftyp"))
        self.routes["/seed"] = static('<title>新标题</title><video src="sample.mp4">', "text/html")
        sync(self.settings, self.catalog)
        self.assertEqual(self.get("/api/all")["list"][0]["vod_name"], "新标题")
        self.catalog.rollback(first["version"])
        self.assertEqual(self.get("/api/all"), home)
        self.assertEqual(self.get("/health")["version"], first["version"])

    def test_grouping_pagination_and_failures(self):
        sync(self.settings, self.catalog)
        api = self.get("/sites.json")["sites"][0]["api"].removeprefix("http://tv.example")
        self.assertEqual(self.get(api), self.get("/api/all"))
        for path, code in [("/api/no-such", 404), ("/api/all?pg=-1", 400), ("/api/all?pg=a", 400),
                           ("/data/library.sqlite3", 404), ("/report", 404)]:
            with self.assertRaises(HTTPError) as error:
                self.get(path)
            self.assertEqual(error.exception.code, code)
        _, current = self.catalog.read()
        rows = [dict(current[0], id=str(i), title=f"Part {i}") for i in range(26)]
        self.assertEqual(len(listing(rows, {"pg": "2"})["list"]), 6)
        self.assertEqual(listing(rows, {"wd": "PART 1"})["total"], 11)
        self.assertEqual(listing(rows, {"ids": "2,1,2"})["list"][0]["vod_id"], "2")
        self.assertEqual(len(config(self.base, rows + [dict(rows[0], source="https://alt.example")],
                                    grouped=True)["sites"]), 2)

    def test_direct_seed_and_check_rotation(self):
        self.routes["/two.mp4"] = self.routes["/sample.mp4"]
        self.settings.seeds = [self.base + "/sample.mp4", self.base + "/two.mp4"]
        self.settings.max_probes = 1
        self.assertEqual(sync(self.settings, self.catalog)["total"], 1)
        self.assertEqual(sync(self.settings, self.catalog)["total"], 2)

    @patch("discovery.network.search")
    def test_peertube_api(self, search):
        search.return_value = [self.base + "/w/abcd1234"]
        self.routes["/robots.txt"] = static("User-agent: *\nAllow: /", "text/plain")
        self.routes["/api/v1/videos/abcd1234"] = static(
            json.dumps({"privacy": {"id": 1}, "name": "Nature", "files": [{"fileUrl": "/sample.mp4"}]}),
            "application/json")
        self.settings.seeds, self.settings.queries = [], ["nature"]
        self.assertEqual(sync(self.settings, self.catalog)["verified"], 1)
        self.assertEqual(self.get("/api/all")["list"][0]["vod_name"], "Nature")
