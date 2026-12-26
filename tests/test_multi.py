"""Offline tests for the separate tvbox-multi branch. Never contact a real source."""

import gzip
import json
import time
from contextlib import redirect_stdout
from datetime import UTC, datetime
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from multi import catalog, documents
from multi.assemble import ROOT
from multi.crawl import collect, read_seeds
from multi.fetch import Archive, Pull, digest
from multi.ledger import Inventory
from multi.live import playlist
from multi.refresh import due, guard, main, update
from multi.roots import rank
from multi.sites import cms_url, dependency, native
from multi.urls import canon
from multi.verify import check

BASE = "https://tvbox.example.org/main/"
API = "https://vod.example.org/api.php/provide/vod/"
SITE = dict(key="a", name="来源", type=1, api=API)


def b(obj):
    return json.dumps(obj, ensure_ascii=False).encode()


class MultiData(TestCase):
    def test_public_data(self):
        self.assertEqual(canon("../folder/mine.json", BASE), "https://tvbox.example.org/folder/mine.json")
        self.assertEqual(
            canon("https://github.com/owner/repo/blob/main/电视.json"),
            "https://raw.githubusercontent.com/owner/repo/main/%E7%94%B5%E8%A7%86.json",
        )
        self.assertEqual(
            canon("https://cdn.jsdelivr.net/gh/o/r@main/a.txt"),
            "https://raw.githubusercontent.com/o/r/main/a.txt",
        )
        for u in (
            "http://user:pass@outside.org/config",
            "file:///tmp/foo",
            "clan://127.0.0.1/config",
            "http://[::1]/tv",
            "http://127.1/c",
            "http://2130706433/a",
            "http://169.254.169.254/x",
            "http://10.2.3.4/json",
            "http://dev.internal/",
            "//other.org/tv",
            "https://raw.githubusercontent.com/jxzy999/TVBoxOS-Config/tvbox-multi/feed/duo.json",
            "https://public.org:88/api",
            "https://s.org/cfg?token=abc",
            "https://s.org/file%3Fpwd%3Da",
            "https://s.org/key=foo/a.json",
            "https://s.org/%2eenv",
            "https://s.org/new.py",
            "https://s.org/../token.json",
            "https://s.org/a%252fb.json",
            "https://s.org/a#frag",
            "https://s.org/a.jar",
            "https://s.org/a.m3u8",
            "https://s.org/p.avi",
            "http://s.org/n%00ame",
            "https://gitlab.com/a/b/-/tree/master",
            "https://s.org/.git/config",
            "https://s.org/media.mp4",
            "https://s.org/proxy/",
        ):
            with self.subTest(u=u):
                self.assertFalse(canon(u))
        self.assertIsNone(rank("spiders/test.json", 120))
        self.assertIsNone(rank("token.txt", 120))
        self.assertIsNone(rank("spider.jar", 120))
        self.assertEqual(rank("多仓.json", 200), 0)

    def test_data_only(self):
        doc = documents.parse(
            dict(url=BASE + "root.json"),
            b'{"urls":[{"url":"./item.json","name":"Mirror"},// hi\n{"url":"./bad.py"},],}',
        )
        self.assertEqual(doc.children, [("Mirror", BASE + "item.json")])
        self.assertFalse(doc.strict)
        self.assertEqual(doc.blocked, 1)
        for bad in (
            b"eval({'x':1})",
            b"<html><body>TVBox</body></html>",
            b"123",
            b'{"sites":[1],"x":NaN}',
            b"\0\0",
        ):
            self.assertEqual(documents.parse(dict(url=BASE + "c"), bad).state, "UNRECOGNIZED")
        self.assertTrue(documents.x3_shape(dict(sites=[SITE])))
        for doc in (
            dict(sites=[SITE, SITE]),
            dict(sites=[dict(SITE, type="t")]),
            dict(sites=[SITE], parses=[{}]),
            dict(sites=[SITE], rules=[dict(host="h", rule=2)]),
        ):
            self.assertFalse(documents.x3_shape(doc))

    def test_explicit_readme(self):
        content = "## TVBox 多仓\n订阅 https://public.org/x.json\n安装包 https://public.org/a.apk\n密码 https://public.org/keys.json"
        cfg = documents.parse(dict(url=BASE + "README.md"), content.encode())
        self.assertEqual(cfg.children, [("", "https://public.org/x.json")])

    def test_native_constraints(self):
        self.assertEqual(native(SITE)["key"], native(dict(SITE, api=API + "?ac=list"))["key"])
        self.assertEqual(
            native(SITE)["api"], native(dict(SITE, api="csp_HBcms10CAT", type=3, ext=API))["api"]
        )
        for kwargs in (
            dict(type=3),
            dict(type=4),
            dict(ext="https://a.org/x"),
            dict(playUrl="some"),
            dict(header={"test": 1}),
            dict(jar="remote"),
            dict(token="s"),
            dict(name="夸克云盘"),
            dict(name="需要代理"),
            dict(api=API + "?unknown=1"),
            dict(api=API + "?token=1"),
            dict(api="http://127.0.0.1/api.php"),
            dict(api=API + "at/xml"),
        ):
            with self.subTest(kwargs=kwargs):
                self.assertIsNone(native(dict(SITE, **kwargs)))
        self.assertEqual(dependency(dict(name="云盘", api="proxy://play")), (True, True))
        self.assertEqual(cms_url(API + "?at=json&ac=detail"), API + "?at=json")
        self.assertEqual(playlist("./test.m3u", BASE), BASE + "test.m3u")
        self.assertFalse(playlist("./test.m3u8", BASE))
        self.assertFalse(playlist("http://user:pass@foo.org/a.txt"))

    def test_home_proof(self):
        self.assertEqual(
            catalog.inspect(b({"class": [{"type_id": 1, "type_name": "分类"}]}), 1), ("CATALOG", 1, 0)
        )
        self.assertEqual(
            catalog.inspect(b"<rss><list><video><id>12</id><name>Test</name></video></list></rss>", 0),
            ("CATALOG", 0, 1),
        )
        for payload in [
            b'{"list":[]}',
            b'{"class":[{}]}',
            b'{"code":200}',
            b"<html>ok</html>",
            b'{"list":[{"vod_id":"1","vod_name":""}]}',
            b'{"list":[null]}',
        ]:
            self.assertNotEqual(catalog.inspect(payload, 1)[0], "CATALOG")
        self.assertEqual(catalog.inspect(b"<!DOCTYPE root><rss/>", 0)[0], "INVALID")

    def test_gate(self):
        stamp = "2026-12-30T23:59:58Z"
        prior = dict(completed_at=stamp)
        t = datetime.fromisoformat(stamp).timestamp()
        self.assertFalse(due(prior, t + 259199))
        self.assertTrue(due(prior, t + 259200))
        self.assertTrue(due(None, t))
        self.assertFalse(
            due(
                dict(completed_at="2028-02-28T22:00:00+08:00"),
                datetime(2028, 3, 2, 13, tzinfo=UTC).timestamp(),
            )
        )
        with self.assertRaises(ValueError):
            due(dict(completed_at="2026-12-01T00:00:00"), t)
        with self.assertRaises(ValueError):
            guard({"fresh_sites": 7}, {"fresh_sites": 3})


class MultiFiles(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.work = self.dir / "private"
        self.out = self.dir / "feed"
        self.a = Archive(self.work / "work")
        self.root = BASE + "duo.json"
        self.a.save(
            self.root,
            "OK",
            b(
                dict(
                    storeHouse=[
                        dict(sourceUrl="first.json"),
                        dict(sourceUrl="second.json"),
                        dict(sourceUrl="mixed.json"),
                    ]
                )
            ),
        )
        self.a.save(
            BASE + "first.json",
            "OK",
            b(
                dict(
                    urls=[
                        dict(url="duo.json"),
                        dict(url="second.json"),
                        dict(url="script.js"),
                        dict(url="third.json"),
                    ]
                )
            ),
        )
        self.a.save(
            BASE + "second.json",
            "OK",
            b(
                dict(
                    sites=[SITE],
                    lives=[dict(name="直播", url="./public.m3u")],
                    untrusted="SECRET_VALUE_NOT_FOR_GIT",
                )
            ),
        )
        self.a.save(BASE + "third.json", "OK", b(dict(sites=[dict(SITE, key="b", name="复制")])))
        self.a.save(
            BASE + "mixed.json",
            "OK",
            b(
                dict(
                    sites=[dict(key="q", type=3, name="夸克网盘", api="csp_Quark", ext="proxy://remote")],
                    spider="SECRET_JAR",
                )
            ),
        )
        d = self.work / "catalog"
        d.mkdir()
        self.result = d / (digest(API) + ".json")
        self.result.write_bytes(
            b({"at": int(time.time()), "url": API, "1": dict(status="CATALOG", categories=2, items=1)})
        )

    def build(self):
        return update(self.out, self.work, [self.root], network=False)

    def test_expansion(self):
        records, edges, stats = collect(self.a, [self.root])
        self.assertEqual(len(records), 5)
        self.assertEqual(stats["blocked_references"], 1)
        self.assertGreater(stats["duplicate_references"], 0)
        self.assertEqual(len(collect(self.a, [self.root], depth=0)[0]), 1)
        self.assertEqual(len(collect(self.a, [self.root], limit=2)[0]), 2)
        origin = Inventory(self.out).ingest(records, edges, self.a)
        self.assertEqual(len(origin.productive), 5)
        self.assertEqual(len(origin.native.variants), 1)

    def test_offline_pipeline(self):
        with mock.patch("socket.getaddrinfo", side_effect=AssertionError("network request")):
            s = self.build()
        self.assertEqual(s["catalogue_sites"], 1)
        self.assertEqual(s["original_lines"], 2)
        self.assertEqual(s["drive_lines"], 1)
        self.assertEqual(s["proxy_lines"], 1)
        self.assertEqual(s["live_subscriptions"], 1)
        self.assertEqual(s["all_lines"], 3)
        self.assertEqual(check(self.out), s)
        body = b"".join(p.read_bytes() for p in self.out.rglob("*") if p.is_file())
        self.assertNotIn(b"SECRET_", body)
        self.assertNotIn(b"csp_", body)
        self.assertNotIn(b"proxy://", body)
        index = json.loads((self.out / "duo.json").read_bytes())
        self.assertEqual(index["urls"][0]["url"], ROOT + "lines/cms-001.json")
        with redirect_stdout(StringIO()) as text, mock.patch("multi.refresh.update") as action:
            main(["--if-due", "--output", str(self.out)])
            action.assert_not_called()
        self.assertIn("Skipped", text.getvalue())

    def test_no_empty_or_tampered_publish(self):
        self.result.write_bytes(b({"at": 1, "url": API, "1": dict(status="EMPTY", categories=0, items=0)}))
        with self.assertRaises(ValueError):
            self.build()
        self.assertFalse(self.out.exists())
        self.setUp()
        self.build()
        path = self.out / "lines/cms-001.json"
        cfg = json.loads(path.read_bytes())
        cfg["sites"][0]["jar"] = "http://evil.org/app.jar"
        path.write_bytes(b(cfg))
        with self.assertRaises(ValueError):
            check(self.out)

    def test_stale_and_withdrawn(self):
        self.build()
        for status, held in [("HTTP_503", True), ("HTTP_404", False), ("HTTP_403", False)]:
            self.a.save(BASE + "second.json", status)
            records, edges, _ = collect(self.a, [self.root])
            i = Inventory(self.out).ingest(records, edges, self.a)
            self.assertEqual(bool(i.retained), held)
            self.assertEqual(len(i.public_originals()["original"]), 1)

    def test_dns_redirect_and_cache(self):
        p = Pull(self.work / "work")
        with mock.patch("socket.getaddrinfo", return_value=[(2, 1, 6, "", ("127.0.0.1", 0))]):
            self.assertEqual(p.approved("public.org"), "NON_PUBLIC_DNS")
        with mock.patch.object(p, "read", return_value=("REDIRECT", BASE + "loop")):
            self.assertEqual(p.one(BASE + "loop"), "REDIRECT_LOOP")
            self.assertEqual(p.one(BASE + "loop"), "CACHED")
        r = self.a.record(self.root)
        (self.a.data / (r["sha"] + ".gz")).write_bytes(gzip.compress(b"not-original"))
        with self.assertRaises(ValueError):
            self.a.read(r)

    def test_seed_validation(self):
        p = self.dir / "seeds"
        p.write_text("# notes\n" + self.root + "\n" + self.root + "\n")
        self.assertEqual(read_seeds(p), [self.root])
        p.write_text(self.root + "\n" + BASE + "private/foo\n")
        with self.assertRaises(ValueError):
            read_seeds(p)
