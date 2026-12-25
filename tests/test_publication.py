"""Exercise one version through both the live service and the exported files."""

import json
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import urlopen

from app import export
from discovery.catalog import Catalog
from discovery.crawl import Settings, sync
from discovery.demo import media, static
from discovery.network import Client
from discovery.server import make_server


def document(data):
    return static(json.dumps(data), "application/json")


class PublicationTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.catalog = Catalog(tmp.name, Client([]))
        self.routes = {
            "/sample.mp4": media(b"\0\0\0\x18ftypisom" + b"a" * 64),
            "/index": document({"urls": [{"name": "甲", "url": "./tv/a"},
                                        {"name": "乙", "url": "./tv/b"}]}),
            "/tv/a": document({"sites": [{"key": "a", "type": 1, "api": "./vod"},
                                         {"key": "b", "type": 1, "api": "./html"}],
                               "lives": [{"name": "频道", "url": "./list.txt"}]}),
            "/tv/b": document({"sites": [{"key": "alt", "type": 1, "api": "./vod"},
                                         {"key": "a", "type": 0, "api": "./xml"}]}),
            "/tv/vod": document({"list": [{"vod_id": "42"}]}),
            "/tv/html": static("<html>Not an API</html>", "text/html"),
            "/tv/list.txt": static("测试,http://media.example/live.m3u8", "text/plain"),
            "/tv/xml": static("<rss><list><video><id>1</id></video></list></rss>", "text/xml"),
        }
        self.server = make_server("127.0.0.1", 0, "http://tv.example", self.catalog, self.routes)
        self.base = "http://127.0.0.1:" + str(self.server.server_port)
        self.catalog.client = Client([self.base], delay=0)
        self.settings = Settings("http://tv.example", [self.base], upstreams=[self.base + "/index"])
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def get(self, path):
        with urlopen(self.base + path, timeout=2) as response:
            return json.load(response)

    def test_both_pipelines_and_stable_endpoint(self):
        self.settings.seeds = [self.base + "/sample.mp4"]
        result = sync(self.settings, self.catalog)
        self.assertEqual((result["verified"], result["configs"]), (1, 2))
        for status in ("checked-live", "checked-xml", "checked-json", "check-failed"):
            self.assertEqual(result["statuses"][status], 1)
        merged = self.get("/config.json")
        self.assertEqual(len(merged["sites"]), 3)
        self.assertEqual(len({s["key"] for s in merged["sites"]}), 3)
        self.assertEqual(merged["sites"][0]["key"], "discovery_all")
        self.assertEqual(len(merged["lives"]), 1)
        lines = self.get("/duo.json")["urls"]
        self.assertEqual(lines[0]["url"], "http://tv.example/config.json")
        path = lines[1]["url"].removeprefix("http://tv.example")
        line = self.get(path)
        self.assertEqual([s["key"] for s in line["sites"]], ["a"])
        self.assertNotIn("urls", line)
        export(self.settings, self.catalog)
        for name in ("duo.json", "config.json", "sites.json"):
            self.assertEqual(self.get("/" + name), json.loads((self.directory / name).read_text("utf-8")))
        self.routes["/tv/a"] = document({"sites": [{"key": "new", "type": 1, "api": "./vod"}]})
        sync(self.settings, self.catalog)
        self.assertEqual(self.get(path)["sites"][0]["key"], "new")
        self.catalog.rollback(result["version"])
        self.assertEqual(self.get(path), line)
        self.assertEqual(self.get("/config.json"), merged)

    def test_upstream_only_outage_and_revocation(self):
        first = sync(self.settings, self.catalog)
        self.assertEqual(first["total"], 0)
        self.assertEqual(len(self.get("/config.json")["sites"]), 2)
        self.assertEqual(self.catalog.history()[0]["lines"], 2)
        self.routes.pop("/index")
        failed = sync(self.settings, self.catalog)
        self.assertEqual((failed["configs"], failed["version"]), (0, first["version"]))
        self.assertEqual(self.get("/health")["lines"], 2)
        self.catalog.configure(Client([], delay=0), self.settings)
        with self.assertRaises(HTTPError) as error:
            self.get("/config.json")
        self.assertEqual(error.exception.code, 503)
        with self.assertRaises(ValueError):
            self.catalog.rollback(first["version"])

    def test_revoked_export_is_withdrawn(self):
        sync(self.settings, self.catalog)
        export(self.settings, self.catalog)
        self.catalog.configure(Client([], 0), self.settings)
        export(self.settings, self.catalog)
        self.assertFalse(list(self.directory.glob("*.json")))

    def test_outage_does_not_reassign_saved_keys(self):
        sync(self.settings, self.catalog)
        before = self.get("/config.json")
        self.routes.pop("/tv/a")
        self.assertEqual(sync(self.settings, self.catalog)["configs"], 1)
        self.assertEqual(self.get("/config.json"), before)

    def test_line_survives_changing_redirect_target(self):
        def redirect(target):
            self.routes["/tv/a"] = lambda handler: handler.send(302, b"", headers={"Location": target})
            self.routes[target] = document({"sites": [{"key": target[1:], "type": 1, "api": "/tv/vod"}]})
            sync(self.settings, self.catalog)
            return self.get("/duo.json")["urls"]
        links = redirect("/v1.json")
        self.assertEqual(redirect("/v2.json"), links)
        path = links[1]["url"].removeprefix("http://tv.example")
        self.assertEqual(self.get(path)["sites"][0]["key"], "v2.json")

    def test_disabled_plugins_cannot_return_from_history(self):
        self.routes["/index"] = document({"spider": "./test.jar", "sites": [
            {"key": "example", "type": 3, "api": "csp_Example"}]})
        self.settings.allow_plugins = True
        result = sync(self.settings, self.catalog)
        self.assertEqual(self.get("/config.json")["sites"][0]["jar"], self.base + "/test.jar")
        self.settings.allow_plugins = False
        reopened = Catalog(self.directory, self.catalog.client, self.settings)
        self.assertEqual(reopened.snapshot(result["version"])[2], [])

    def test_checks_rotate_and_skip_unverified(self):
        self.settings.max_checks = 1
        first = sync(self.settings, self.catalog)
        self.assertEqual(first["statuses"]["check-deferred"], 3)
        self.assertEqual(len(self.get("/config.json")["sites"]), 1)
        for _ in range(3):
            sync(self.settings, self.catalog)
        self.assertEqual(len(self.get("/config.json")["sites"]), 2)
        self.assertEqual(len(self.get("/config.json")["lives"]), 1)

    def test_upgrade_old_catalog(self):
        with closing(self.catalog.connect()) as db, db:
            db.execute("DROP TABLE releases")
            db.execute("CREATE TABLE releases(id INTEGER PRIMARY KEY, created INTEGER, total INTEGER, videos TEXT)")
            db.execute("INSERT INTO releases VALUES (1, 123, 0, '[]')")
            db.execute("INSERT INTO current VALUES (1, 1)")
        reopened = Catalog(self.directory, self.catalog.client, self.settings)
        self.assertEqual(reopened.snapshot(), (1, [], []))
        self.assertEqual(sync(self.settings, reopened)["version"], 2)

    def test_invalid_settings(self):
        for options in (dict(allow_plugins="false"), dict(max_configs=True), dict(max_checks=-1)):
            with self.assertRaises(ValueError):
                Settings(self.base, [], upstreams=[self.base + "/index"], **options)
