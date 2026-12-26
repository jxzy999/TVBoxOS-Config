"""Offline tests for the separate tvbox-multi branch. Never contact a real source."""

import gzip
import hashlib
import json
import time
from contextlib import redirect_stdout
from datetime import UTC, datetime
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock
from urllib.error import HTTPError
from urllib.parse import urlsplit

from multi import bootstrap, catalog, delivery, discover, documents
from multi.assemble import ROOT, order
from multi.crawl import collect, read_seeds
from multi.fetch import Archive, CyclePauses, GatewayOutage, Pull, digest
from multi.file_check import compare
from multi.inventory import inventory
from multi.labs import Client, Paused
from multi.ledger import Inventory, project
from multi.live import ListReader, inspect_list, playlist, sample_lists
from multi.pace import Budget
from multi.refresh import due, guard, main, update
from multi.register import (
    candidates,
    changes,
    expanded_candidates,
    repositories,
    write_seeds,
)
from multi.review import review
from multi.roots import git_blob_id, rank
from multi.search import matches, published_site, sample, search_url
from multi.selection import coverage
from multi.sites import cms_url, dependency, native
from multi.urls import canon
from multi.verify import check

BASE = "https://tvbox.example.org/main/"
API = "https://vod.example.org/api.php/provide/vod/"
SITE = dict(key="a", name="来源", type=1, api=API)


def b(obj):
    return json.dumps(obj, ensure_ascii=False).encode()


class MultiData(TestCase):
    def test_search_evidence_before_host_diversity(self):
        def row(host, key, status):
            site = dict(SITE, key=key, api=f"https://{host}.example.org/api.php", searchable=1)
            result = dict(categories=1, items=1, search=dict(status=status))
            return dict(site=site, catalog=result, sources=["upstream"])

        sites = [
            row("a", "1", "MATCH"),
            row("a", "2", "MATCH"),
            row("b", "3", "NO_MATCH"),
            row("c", "4", "MATCH"),
        ]
        self.assertEqual([r["site"]["key"] for r in order(sites)], ["1", "4", "2", "3"])

    def test_public_data(self):
        self.assertEqual(canon("../folder/mine.json", BASE), "https://tvbox.example.org/folder/mine.json")
        self.assertFalse(canon("https://" + ("abcd" * 8) + ".example.org/api.php/provide/vod/"))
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

    def test_comments_and_semantic_duplicates(self):
        raw = b(dict(sites=[SITE]))
        cfg = documents.parse(dict(url=BASE + "a.json"), raw)
        mirror = documents.parse(dict(url=BASE + "b.json"), raw.replace(b"{", b"{/* note */", 1))
        self.assertTrue(mirror.compatible)
        self.assertFalse(mirror.strict)
        self.assertEqual(cfg.normalized, mirror.normalized)
        self.assertNotEqual(cfg.sha, mirror.sha)
        self.assertFalse(documents.parse(dict(url=BASE + "c"), raw[:-1] + b",}").compatible)
        self.assertFalse(canon("https://public.org/x:/config.txt"))

    def test_search_proof(self):
        self.assertEqual(search_url(SITE), API + "?wd=%E4%B8%AD%E5%9B%BD&ac=detail")
        self.assertNotIn("ac=", search_url(dict(SITE, type=0)))
        self.assertEqual(matches(b(dict(list=[dict(vod_id=1, vod_name="中国地理")])), 1), ("MATCH", 1))
        self.assertEqual(matches(b(dict(list=[dict(vod_id=1, vod_name="其他节目")])), 1), ("NO_MATCH", 0))
        self.assertEqual(
            matches("<rss><list><video><name>中国</name><id>1</id></video></list></rss>".encode(), 0),
            ("MATCH", 1),
        )
        for payload in (b'{"code":200}', b"<!DOCTYPE rss><rss></rss>", b'{"list":[null]}'):
            self.assertNotEqual(matches(payload, 0)[0], "MATCH")
        self.assertEqual(published_site(native(SITE), dict(search=dict(status="NO_MATCH")))["quickSearch"], 0)
        self.assertEqual(
            published_site(native(dict(SITE, quickSearch=0)), dict(search=dict(status="MATCH")))[
                "quickSearch"
            ],
            0,
        )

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

    def test_list_signatures(self):
        prefix = b"#EXTM3U\n#EXTINF:-1,channel A\nhttps://cdn.example.org/a\n#EXTINF:-1,channel B\nhttps://cdn.example.org/b\n"
        self.assertEqual(inspect_list(prefix), ("M3U", 2))
        self.assertEqual(inspect_list(b"#EXT-X-STREAM-INF:some\n" + prefix), ("NOT_LIST", 0))
        text = b"channel A,https://cdn.example.org/a\nchannel B,https://cdn.example.org/b"
        self.assertEqual(inspect_list(text), ("TXT", 2))
        self.assertEqual(inspect_list(text.replace(b"/b", b"/a")), ("NO_GROUP", 1))
        self.assertEqual(inspect_list(text.replace(b"cdn.example.org", b"127.0.0.1")), ("NO_GROUP", 0))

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

    def test_three_day_calendar(self):
        for before, early, ready in (
            ("2026-12-30", "2027-01-01", "2027-01-02"),
            ("2028-02-28", "2028-03-01", "2028-03-02"),
            ("2027-02-28", "2027-03-02", "2027-03-03"),
            ("2026-04-30", "2026-05-02", "2026-05-03"),
        ):
            state = dict(completed_at=before + "T03:25:00Z")

            def tick(day):
                return datetime.fromisoformat(day + "T02:17:00Z").timestamp()

            self.assertFalse(due(state, tick(early), by_day=True))
            self.assertTrue(due(state, tick(ready), by_day=True))
            self.assertFalse(due(state, tick(ready)))

    def test_project_filter(self):
        good = dict(full_name="o/p", private=False, default_branch="main")
        projects = [
            good,
            dict(good, private=True),
            dict(good, archived=True),
            dict(good, visibility="private"),
            dict(good, full_name="o/../p"),
        ]
        self.assertEqual(list(repositories(projects)), [dict(repo="o/p", branch="main")])

    def test_daily_scheduler_over_leap_year_and_missed_run(self):
        start = datetime(2027, 1, 1, 2, 17, tzinfo=UTC).timestamp()
        previous = None
        days = []
        for day in range(731):
            tick = start + day * 86400
            if due(previous, tick, by_day=True):
                if day == 60:  # A failed fetch must not advance the success record.
                    continue
                days.append(day)
                finish = datetime.fromtimestamp(tick + 600 + day % 91 * 60, UTC)
                previous = {"completed_at": finish.isoformat()}
        self.assertEqual(days, list(range(0, 60, 3)) + list(range(61, 731, 3)))

    def test_inactive_example(self):
        raw = (Path(__file__).parents[1] / "multi/examples/refresh.yml.example").read_text()
        self.assertIn("17 2 * * *", raw)
        self.assertNotIn("*/6", raw)
        self.assertIn("--check-due --by-day", raw)
        self.assertIn("--if-due --by-day", raw)
        self.assertIn("git push origin HEAD:refs/heads/tvbox-multi", raw)
        self.assertNotIn("refs/heads/publish", raw)


class PublicLabs(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.work = Path(folder.name)
        self.api = Client("gitlab.com", self.work)
        self.open = dict(
            id=12, path_with_namespace="group/sub/repo", default_branch="main", visibility="public"
        )

    def test_public_roots_and_partial_inventory(self):
        manifest = [
            self.open,
            dict(self.open, id=15, visibility="private"),
            dict(self.open, id=13, path_with_namespace="name/TVBox"),
            dict(self.open, id=14, archived=True),
        ]
        seed = dict(path="duo.json", id="a" * 40, type="blob", mode="100644")
        root = [
            seed,
            dict(seed, path="same.json"),
            dict(seed, path="pass.jar", id="b" * 40),
            dict(seed, path="data.json", mode="120000"),
            dict(seed, path="cookie.json", id="c" * 40),
        ]
        with mock.patch.object(self.api, "page", side_effect=[manifest, root]) as p:
            self.assertEqual(self.api.scan(1, 1), 1)
            self.assertEqual(p.call_count, 2)
        with mock.patch.object(Pull, "read", return_value=("OK", b(dict(sites=[SITE])))) as get:
            self.assertEqual(self.api.read(5), {"OK": 1})
            self.assertEqual(self.api.read(5), {})
            get.assert_called_once_with("https://gitlab.com/group/sub/repo/-/raw/main/duo.json")
        urls = read_seeds(self.work / "gitlab-links.txt")
        self.assertEqual(project(urls[0]), "gitlab.com/group/sub/repo")
        self.assertEqual(list(candidates(Archive(self.work / "work"), urls)), [("SITES", urls[0])])
        stats = inventory(self.work, urls, self.work / "review")
        self.assertEqual(stats["projects"], 2)
        self.assertEqual(stats["platforms"]["gitlab.com"]["directory_status"], {"OK": 1, "PENDING": 1})
        summary = coverage(self.work)["platforms"]["gitlab.com"]
        self.assertEqual(summary["directories_pending"], 1)
        self.assertEqual(summary["unique_objects"], 1)
        self.assertEqual(summary["results"], {"OK": 1})
        with mock.patch.object(self.api, "page", return_value=[]) as p:
            self.assertEqual(self.api.scan(1, 15), 1)
            p.assert_called_once_with("/13/repository/tree?per_page=100")

    def test_github_directory_pauses_and_restarts_at_first_unread(self):
        folder = self.work / "trees"
        repos = [dict(repo=f"example/demo{i}", branch="main") for i in range(3)]
        failure = HTTPError("https://api.github.com/", 429, "wait", {"Retry-After": "7200"}, None)
        with (
            mock.patch("multi.pace.time.time", return_value=100000) as t,
            mock.patch("multi.pace.time.sleep"),
            mock.patch("multi.discover.public_tree") as get,
        ):
            get.side_effect = [dict(state="OK", files=[]), failure]
            self.assertEqual(
                discover.trees(repos, folder, workers=1), {"OK": 1, "HTTP_429": 1, "DEFERRED": 1}
            )
            t.return_value = 107199
            self.assertEqual(discover.trees(repos, folder, workers=1), {"CACHED": 1, "DEFERRED": 2})
            self.assertEqual(get.call_count, 2)
            t.return_value = 107201
            get.side_effect = None
            get.return_value = dict(state="OK", files=[])
            self.assertEqual(discover.trees(repos, folder, workers=1), {"CACHED": 1, "OK": 2})
            self.assertEqual(get.call_count, 4)

    def test_candidate_gateway_errors_leave_no_permanent_file_failure(self):
        folder = self.work / "blobs"
        items = [
            dict(
                url=f"https://raw.githubusercontent.com/example/demo/main/{i}.txt", size=100, blob=f"{i:040x}"
            )
            for i in range(6)
        ]
        service = mock.Mock()
        service.open.side_effect = HTTPError(items[0]["url"], 503, "gateway", {}, None)
        with (
            mock.patch("multi.pace.time.time", return_value=200000) as t,
            mock.patch("multi.pace.time.sleep"),
            mock.patch("multi.bootstrap.urllib.request.build_opener", return_value=service),
        ):
            self.assertEqual(bootstrap.fetch(items, folder, workers=1), {"DEFERRED": 6})
            self.assertEqual(service.open.call_count, 4)
            self.assertFalse(list(folder.glob("*.json")))
            t.return_value = 200179
            self.assertFalse(Budget(4, folder).allowed())
            t.return_value = 200181
            self.assertTrue(Budget(4, folder).allowed())
            service.open.side_effect = HTTPError(items[0]["url"], 404, "gone", {}, None)
            self.assertEqual(bootstrap.fetch(items, folder, workers=1), {"HTTP_404": 6})
            self.assertEqual(bootstrap.fetch(items, folder, workers=1), {"CACHED": 6})
            self.assertEqual(service.open.call_count, 10)

    def test_request_spacing_can_only_slow_down_discovery(self):
        with self.assertRaises(ValueError):
            Client("gitlab.com", self.work, interval=-1)
        api = Client("gitlab.com", self.work, interval=65)
        with mock.patch("multi.labs.time.monotonic") as clock, mock.patch("multi.labs.time.sleep") as delay:
            clock.return_value = 100
            api.before_request()
            delay.assert_not_called()
            clock.return_value = 107
            api.before_request()
            delay.assert_called_once_with(58)
            delay.reset_mock()
            clock.return_value = 212
            api.before_request(minimum_wait=2)
            delay.assert_called_once_with(2)
            clock.return_value = 220
            delay.side_effect = lambda _: api.save_pause("QUOTA_LOW")
            with self.assertRaises(Paused):
                api.before_request()
            self.assertEqual(api.last_start, 212)

    def test_lab_cooldown_survives_invocations(self):
        with self.assertRaises(ValueError):
            Client("unlisted.example.org", self.work)
        with mock.patch("multi.labs.time.time", return_value=123000):
            with self.assertRaises(Paused):
                self.api.stop("7200")
        again = Client("gitlab.com", self.work)
        with (
            mock.patch("multi.labs.time.time", return_value=129000),
            mock.patch.object(again.opener, "open") as get,
        ):
            with self.assertRaises(Paused):
                again.scan(1, 1)
            get.assert_not_called()
        with mock.patch("multi.labs.time.time", return_value=130201):
            again.ready()

    def test_only_verified_bytes_can_deduplicate_discovery(self):
        origin = "https://raw.githubusercontent.com/group/repo/main/duo.json"
        mirror = "https://gitlab.com/group/repo/-/raw/main/duo.json"
        payload = b(dict(sites=[SITE]))
        sha = git_blob_id(payload)
        p = self.api.folder / "7.json"
        p.write_bytes(b(dict(repo="group/repo", branch="main", state="OK", files=[["duo.json", sha]])))
        (self.work / "blobs").mkdir()
        (self.work / "blobs" / (sha + ".json")).write_bytes(b({"url": origin, "state": "OK"}))
        archive = Archive(self.work / "work")

        def plan():
            return list(self.api.plan(archive, new_content=True))

        self.assertEqual(plan(), [(0, mirror, "NEW")])
        archive.save(origin, "OK", b"file has changed")
        self.assertEqual(plan(), [(0, mirror, "NEW")])
        archive.save(origin, "OK", payload)
        self.assertEqual(plan(), [(0, mirror, "DUPLICATE_CONTENT")])
        with mock.patch.object(Pull, "read", return_value=("OK", payload)) as get:
            self.assertEqual(self.api.read(3, new_content=True), {})
            self.assertFalse(archive.path(mirror).exists())
            get.assert_not_called()
            self.assertEqual(self.api.read(1), {"OK": 1})
            get.assert_called_once_with(mirror)
            self.assertEqual(plan(), [(0, mirror, "OK")])

    def test_throttled_file_resumes_once_with_prior_timestamp(self):
        url = "https://gitlab.com/group/repo/-/raw/main/duo.json"
        archive = Archive(self.work / "work")
        archive.save(url, "HTTP_429", observed=120000)
        items = [(0, url, "a" * 40)]
        with (
            mock.patch.object(self.api, "objects", return_value=items),
            mock.patch.object(Pull, "read", return_value=("HTTP_429", b"")) as get,
            mock.patch("multi.labs.time.time") as t,
        ):
            t.return_value = 120010
            self.assertEqual(self.api.read(5), {})
            self.api.pause.write_bytes(b({"until": 119990}))
            self.assertEqual(self.api.read(5), {})
            self.api.pause.write_bytes(b({"until": 130000}))
            with self.assertRaises(Paused):
                self.api.read(5)
            get.assert_not_called()
            t.return_value = 130001
            with self.assertRaises(Paused):
                self.api.read(5)
            t.return_value = 140001
            self.assertEqual(self.api.read(5), {})
            self.assertEqual(archive.record(url)["prior"], [{"at": 120000, "status": "HTTP_429"}])
            get.assert_called_once_with(url)

    def test_record_denied_project_without_repeating_it_or_skipping_another(self):
        manifest = [{"id": i, "repo": f"org/{i}", "branch": "main"} for i in (12, 13)]
        (self.work / "gitlab.json").write_bytes(b(manifest))
        failure = HTTPError("https://gitlab.com/", 403, "denied", {}, None)
        with (
            mock.patch("multi.labs.time.sleep"),
            mock.patch("multi.labs.time.time", return_value=120000),
            mock.patch.object(self.api.opener, "open", side_effect=failure) as get,
        ):
            for _ in range(2):
                with self.assertRaises(Paused):
                    self.api.scan(1, 2)
            get.assert_called_once()
        prior = json.loads(self.api.pause.read_bytes())
        self.assertEqual(prior, {"reason": "HTTP_403", "at": 120000, "until": 123600})
        self.assertEqual(json.loads((self.api.folder / "12.json").read_bytes())["state"], "HTTP_403")
        self.assertFalse((self.api.folder / "13.json").exists())
        with mock.patch.object(self.api, "page", return_value=[]) as page:
            self.assertEqual(self.api.scan(1, 2), 1)
            page.assert_called_once_with("/13/repository/tree?per_page=100")

    def test_directory_resumption_retains_first_429_and_last_success_on_low_quota(self):
        manifest = [{"id": i, "repo": f"org/{i}", "branch": "main"} for i in (10, 11)]
        (self.work / "gitlab.json").write_bytes(b(manifest))
        failure = HTTPError("https://gitlab.com/", 429, "wait", {"Retry-After": "7200"}, None)
        success = mock.MagicMock()
        success.__enter__.return_value.read.return_value = b([])
        success.__enter__.return_value.headers = {"RateLimit-Remaining": "2"}
        with (
            mock.patch("multi.labs.time.sleep"),
            mock.patch("multi.labs.time.time") as tick,
            mock.patch.object(self.api.opener, "open", side_effect=[failure, success]) as get,
        ):
            tick.return_value = 130000
            with self.assertRaises(Paused):
                self.api.scan(1, 2)
            tick.return_value += 7199
            with self.assertRaises(Paused):
                self.api.scan(1, 2)
            get.assert_called_once()
            tick.return_value += 2
            with self.assertRaises(Paused):
                self.api.scan(1, 2)
            self.assertEqual(get.call_count, 2)
            self.assertEqual(json.loads(self.api.pause.read_bytes())["reason"], "QUOTA_LOW")
            row = json.loads((self.api.folder / "10.json").read_bytes())
            self.assertEqual((row["state"], row["previous_status"]), ("OK", "HTTP_429"))
            self.assertEqual((row["at"], row["previous_recorded"]), (137201, 130000))
            self.assertFalse((self.api.folder / "11.json").exists())

    def test_old_throttle_records_resume_after_cooldown(self):
        project = dict(id=12, repo="org/tvbox", branch="main")
        (self.work / "gitlab.json").write_bytes(b([project]))
        path = self.api.folder / "12.json"
        path.write_bytes(b(dict(project, state="429")))
        with mock.patch.object(self.api, "page", return_value=[]) as page:
            self.assertEqual(self.api.scan(1, 1), 0)
            self.api.pause.write_bytes(b(dict(until=130000)))
            with mock.patch("multi.labs.time.time", return_value=129999), self.assertRaises(Paused):
                self.api.scan(1, 1)
            page.assert_not_called()
            with mock.patch("multi.labs.time.time", return_value=130001):
                self.assertEqual(self.api.scan(1, 1), 1)
                self.assertEqual(self.api.scan(1, 1), 0)
            page.assert_called_once()
            data = json.loads(path.read_bytes())
            self.assertEqual((data["state"], data["previous_status"], data["at"]), ("OK", "HTTP_429", 130001))
            inventory(self.work, [BASE + "sample.json"], self.work / "review")
            report = (self.work / "review/upstreams.csv").read_text(encoding="utf-8-sig")
            self.assertIn("1970-01-02T12:06:41Z,HTTP_429,", report)

    def test_candidate_alias_redaction(self):
        manifest = [dict(repo="org/tvbox", branch="master"), dict(repo="org/private", branch="main")]
        (self.work / "projects.json").write_bytes(b(manifest))
        stats = inventory(self.work, [BASE + "config.json"], self.work / "review")
        self.assertEqual(stats["project_aliases_redacted"], 1)
        self.assertNotIn("org/private", (self.work / "review/upstreams.csv").read_text())

    def test_discovery_transient_errors_do_not_consume_candidates(self):
        for code, headers, seconds in [(503, {}, 180), (429, {"Retry-After": "7500"}, 7500)]:
            with TemporaryDirectory() as work:
                api = Client("jihulab.com", Path(work))
                failure = HTTPError("https://jihulab.com/", code, "paused", headers, None)
                with (
                    mock.patch("multi.labs.time.sleep"),
                    mock.patch("multi.labs.time.time", return_value=65000),
                    mock.patch.object(api.opener, "open", side_effect=failure) as get,
                ):
                    for _ in range(2):
                        with self.assertRaises(Paused):
                            api.scan(1, 10)
                    get.assert_called_once()
                    self.assertEqual(json.loads(api.pause.read_bytes())["until"], 65000 + seconds)
                    self.assertFalse((Path(work) / "jihulab.json").exists())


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

    def test_links_from_unproductive_lists_remain_traceable(self):
        url = "https://raw.githubusercontent.com/o/p/main/README.md"
        target = BASE + "unavailable.json"
        self.a.save(url, "OK", ("# TVBox 订阅\n" + target + "\n").encode())
        self.a.save(target, "HTTP_404")
        summary = update(self.out, self.work, [self.root, url], network=False)
        links = (self.out / "ledger/links.csv").read_text()
        self.assertEqual(len(links.splitlines()) - 1, summary["crawl"]["links"])
        self.assertIn(digest(url)[:18] + "," + digest(target)[:18] + ",HTTP_404", links)
        self.assertNotIn("unavailable.json", links)
        (self.out / "ledger/links.csv").write_text(links.replace("HTTP_404", "OK"))
        with self.assertRaisesRegex(ValueError, "reference evidence"):
            check(self.out)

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

    def test_calendar_cli_no_upstream_on_first_two_days(self):
        state = self.out / "ledger/current.json"
        state.parent.mkdir(parents=True)
        before = b({"completed_at": "2026-12-30T20:00:00Z"})
        state.write_bytes(before)
        opts = ["--by-day", "--output", str(self.out), "--seeds", str(self.dir / "not-needed")]
        with (
            mock.patch("multi.refresh.update") as update_job,
            mock.patch("multi.refresh.read_seeds") as seeds,
        ):
            for day, expected in [("2026-12-31", "false"), ("2027-01-01", "false"), ("2027-01-02", "true")]:
                tick = datetime.fromisoformat(day + "T02:17:00Z").timestamp()
                with (
                    mock.patch("multi.refresh.time.time", return_value=tick),
                    redirect_stdout(StringIO()) as out,
                ):
                    main(["--check-due", *opts])
                    self.assertEqual(out.getvalue().strip(), expected)
                    if expected == "false":
                        main(["--if-due", *opts])
            update_job.assert_not_called()
            seeds.assert_not_called()
        self.assertEqual(state.read_bytes(), before)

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

    def test_register(self):
        p = self.dir / "project-seeds.txt"
        self.a.save(BASE + "unrelated.txt", "OK", b"plain text")
        urls = [self.root, BASE + "second.json", BASE + "unrelated.txt", BASE + "module.py"]
        found = list(candidates(self.a, urls))
        self.assertEqual(found, [("INDEX", self.root), ("SITES", BASE + "second.json")])
        self.assertEqual(write_seeds(p, [self.root], (url for kind, url in found)), 2)
        self.assertEqual(read_seeds(p), urls[:2])
        delta = self.dir / "new.csv"
        self.assertEqual(changes(delta, self.a, [self.root], found + found), 1)
        csv = delta.read_text(encoding="utf-8-sig")
        self.assertNotIn(self.root, csv)
        self.assertIn("SITES", csv)
        self.assertEqual(csv.count(urls[1]), 1)
        self.assertIn(self.a.record(urls[1])["sha"], csv)
        self.assertNotIn("SECRET_VALUE_NOT_FOR_GIT", csv)
        self.assertEqual(changes(delta, self.a, read_seeds(p), found), 0)
        self.assertEqual(len(delta.read_text().splitlines()), 1)

    def test_review_incremental_inventory_without_network(self):
        base = self.dir / "initial.txt"
        write_seeds(base, [self.root], [])
        sheet = self.dir / "registry"
        seed_file = sheet / "seeds.txt"
        changes_file = sheet / "additions.csv"
        new = BASE + "second.json"
        write_seeds(seed_file, [self.root], [new])
        changes(changes_file, self.a, [self.root], candidates(self.a, [new]))
        (self.work / "projects.json").write_bytes(b([{"repo": "some/repo", "branch": "main"}]))
        inventory(self.work, read_seeds(seed_file), sheet)
        with mock.patch.object(Pull, "read", side_effect=AssertionError("offline only")):
            result = review(sheet, baseline=base, archive=self.a)
        self.assertEqual(result, {"projects": 1, "seeds": 2, "additions": 1, "baseline": 1})
        with self.assertRaisesRegex(ValueError, "baseline"):
            review(sheet, baseline=seed_file)
        original = seed_file.read_bytes()
        seed_file.write_bytes(original + new.encode() + b"\n")
        with self.assertRaisesRegex(ValueError, "duplicate"):
            review(sheet)
        seed_file.write_bytes(original)
        original = changes_file.read_bytes()
        changes_file.write_bytes(original.replace(self.a.record(new)["sha"].encode(), b"0" * 64))
        with self.assertRaisesRegex(ValueError, "evidence"):
            review(sheet, archive=self.a)
        changes_file.write_bytes(original)
        upstreams = sheet / "upstreams.csv"
        upstreams.write_bytes(upstreams.read_bytes().replace(b"PENDING", b"OK"))
        with self.assertRaisesRegex(ValueError, "directory"):
            review(sheet)

    def test_registry_from_expanded_archive(self):
        for name, target in (
            ("readme.txt", "duo.json"),
            ("more.txt", "readme.txt"),
            ("a.txt", "b.txt"),
            ("b.txt", "a.txt"),
            ("dead.txt", "gone.json"),
        ):
            self.a.save(BASE + name, "OK", ("配置 " + BASE + target).encode())
        self.a.save(BASE + "gone.json", "HTTP_404")
        self.a.save(BASE + "login.json", "OK", b(dict(sites=[SITE])))
        with mock.patch.object(Pull, "read", side_effect=AssertionError("offline only")):
            found = {url: kind for kind, url in expanded_candidates(self.a, {BASE + "login.json"})}
        self.assertEqual(found[BASE + "first.json"], "INDEX")
        self.assertEqual(found[BASE + "readme.txt"], "README")
        self.assertEqual(found[BASE + "more.txt"], "LINKS")
        for name in ("a.txt", "b.txt", "dead.txt", "gone.json", "login.json", "second.json"):
            self.assertNotIn(BASE + name, found)
        self.assertIn(("SITES", BASE + "second.json"), expanded_candidates(self.a, {BASE + "second.json"}))

    def test_offline_selection_counts_copies_and_compares_url_evidence(self):
        for folder in ("trees", "blobs"):
            (self.work / folder).mkdir()
        url = "https://raw.githubusercontent.com/example/tvbox/main/duo.json"
        payload = b({"sites": [SITE]})
        oid = git_blob_id(payload)
        tree = {
            "repo": "example/tvbox",
            "branch": "main",
            "state": "OK",
            "files": [[n, oid, len(payload)] for n in ("duo.json", "second.json")],
        }
        (self.work / "trees/source.json").write_bytes(b(tree))

        def counts():
            return coverage(self.work)["platforms"]["github.com"]

        self.assertEqual(counts()["selected_before_deduplication"], 2)
        self.assertEqual(counts()["unique_objects"], 1)
        self.assertEqual(counts()["unread"], 1)
        self.a.save(url, "OK", payload)
        self.assertEqual(counts()["already_checked_at_url"], {"OK": 1})
        self.a.save(url, "OK", payload[::-1])
        self.assertEqual(counts()["already_checked_at_url"], {"CHANGED": 1})
        blob = self.work / "blobs" / oid
        blob.with_suffix(".json").write_bytes(b({"state": "OK"}))
        blob.with_suffix(".gz").write_bytes(gzip.compress(payload))
        self.assertEqual(counts()["git_download"], {"OK": 1})
        self.assertEqual(counts()["already_checked_at_url"], {})
        blob.with_suffix(".gz").write_bytes(gzip.compress(payload[::-1]))
        with self.assertRaisesRegex(ValueError, "Git object"):
            counts()

    def test_git_text_is_separate_from_an_address_check(self):
        for folder in ("trees", "blobs", "git-prefixes"):
            (self.work / folder).mkdir()
        (self.out / "ledger").mkdir(parents=True)
        base = "https://raw.githubusercontent.com/demo/repo/main/"
        data = b"A,https://cdn.example.org/a\nB,https://cdn.example.org/b"
        sha = hashlib.sha1(
            b"blob " + str(len(data)).encode() + b"\0" + data, usedforsecurity=False
        ).hexdigest()
        tree = dict(
            repo="demo/repo",
            branch="main",
            state="OK",
            files=[[name, sha, len(data)] for name in ("a.txt", "b.txt")],
        )
        (self.work / "trees/demo.json").write_bytes(b(tree))
        checks = [
            dict(url=base + "a.txt", status="TXT", at=1000, sample=2),
            dict(url=base + "b.txt", status="HTTP_404", at=1010, sample=0),
            dict(url=base.replace("/main/", "/dev/") + "a.txt", status="TXT", at=1500, sample=2),
        ]
        path = self.out / "ledger/live.jsonl"
        initial = b"\n".join(b(r) for r in checks)
        path.write_bytes(initial)
        receipt = self.work / "git-prefixes" / (sha + ".json")
        receipt.write_bytes(b(dict(sha=sha, sample=data.decode(), at=1300)))
        with mock.patch("multi.file_check.inspect_list", wraps=inspect_list) as inspect:
            rows = sorted(compare(self.work, self.out))
            self.assertEqual(inspect.call_count, 1)
        self.assertEqual([r[1] for r in rows], ["两处均有清单", "仅仓库有清单"])
        self.assertEqual(rows[1][2], "HTTP_404")
        self.assertEqual(path.read_bytes(), initial)
        receipt.write_bytes(b(dict(sha="0" * 40, sample=data.decode(), at=1200)))
        with self.assertRaisesRegex(ValueError, "public directory"):
            list(compare(self.work, self.out))
        blob = self.work / "blobs" / sha
        blob.with_suffix(".json").write_bytes(b(dict(at=1400, state="OK")))
        blob.with_suffix(".gz").write_bytes(gzip.compress(data))
        self.assertEqual({row[7] for row in compare(self.work, self.out)}, {"同轮 Git 文件开头"})
        blob.with_suffix(".gz").write_bytes(gzip.compress(data[::-1]))
        with self.assertRaisesRegex(ValueError, "Git payload"):
            list(compare(self.work, self.out))

    def test_failed_refresh_preserves_previous(self):
        self.build()
        before = {p: p.read_bytes() for p in self.out.rglob("*") if p.is_file()}
        with mock.patch.object(Pull, "read", return_value=("HTTP_503", b"")):
            with self.assertRaises(ValueError):
                update(self.out, self.dir / "network-failure", [self.root], network=True)
        self.assertEqual(before, {p: p.read_bytes() for p in self.out.rglob("*") if p.is_file()})

    def test_recheck_history(self):
        r = json.loads(self.result.read_bytes())
        r["prior"] = [dict(status="TIMEOUT", at=r["at"] - 100)]
        self.result.write_bytes(b(r))
        report = self.build()
        self.assertEqual(report["catalogue_recoveries"], 1)
        self.assertEqual(report["catalogue_retries"], 1)
        probes = (self.out / "ledger/probes.csv").read_text()
        self.assertIn("TIMEOUT", probes)
        self.assertIn("CATALOG", probes)

    def test_replay_includes_latest_search_and_list_samples(self):
        stamp = int(time.time()) + 50
        for folder, url, row in (
            ("live-samples", BASE + "public.m3u", dict(status="M3U", sample=3, at=stamp)),
            ("search", search_url(SITE), dict(status="MATCH", matches=1, at=stamp + 5)),
        ):
            path = self.work / folder
            path.mkdir()
            (path / (digest(url) + ".json")).write_bytes(b(row))
        self.assertEqual(datetime.fromisoformat(self.build()["completed_at"]).timestamp(), stamp + 5)
        check(self.out)
        live = self.out / "ledger/live.jsonl"
        content = json.loads(live.read_bytes())
        live.write_bytes(b(dict(content, at=stamp + 6)))
        with self.assertRaisesRegex(ValueError, "inconsistent probe times"):
            check(self.out)
        live.write_bytes(b(dict(content, prior=[dict(at=stamp + 1, status="GATEWAY_ERROR")])))
        with self.assertRaisesRegex(ValueError, "inconsistent probe times"):
            check(self.out)

    def test_publication_receipt_only_checks_our_own_files(self):
        self.build()
        receipt = self.dir / "delivery.json"
        count = len([p for p in self.out.rglob("*") if p.is_file()])
        with (
            mock.patch("multi.delivery.urllib.request.build_opener") as factory,
            mock.patch("multi.delivery.time.sleep"),
        ):
            with self.assertRaisesRegex(ValueError, "incomplete"):
                delivery.inspect(self.out, receipt)
            factory.assert_not_called()

            def download(req, timeout):
                self.assertTrue(req.full_url.startswith(ROOT))
                body = (self.out / req.full_url[len(ROOT) :]).read_bytes()
                response = mock.MagicMock()
                response.__enter__.return_value = response
                response.status = 200
                response.read.return_value = body
                return response

            send = factory.return_value.open
            send.side_effect = download
            self.assertEqual(delivery.inspect(self.out, receipt, download=True), count)
            self.assertEqual(delivery.inspect(self.out, receipt), count)
            self.assertEqual(delivery.inspect(self.out, receipt, download=True), count)
            self.assertEqual(send.call_count, count)
            proof = json.loads(receipt.read_bytes())
            del proof["duo.json"]
            receipt.write_bytes(b(proof))

            def stale(req, timeout):
                response = download(req, timeout)
                response.read.return_value = b"stale"
                return response

            send.side_effect = stale
            with self.assertRaisesRegex(ValueError, "mismatch"):
                delivery.inspect(self.out, receipt, download=True)
            self.assertEqual(json.loads(receipt.read_bytes()), proof)
            send.side_effect = download
            self.assertEqual(delivery.inspect(self.out, receipt, download=True), count)
            self.assertEqual(send.call_count, count + 2)
            proof["all.json"]["url"] = "https://example.org/wrong"
            receipt.write_bytes(b(proof))
            with self.assertRaisesRegex(ValueError, "receipt does not match"):
                delivery.inspect(self.out, receipt, download=True)
            self.assertEqual(send.call_count, count + 2)

    def test_streams_are_never_fetched(self):
        url = BASE + "public.m3u"
        data = b"#EXTM3U\n#EXTINF:-1,a\nhttps://cdn.example.org/a\n#EXTINF:-1,b\nhttps://cdn.example.org/b"
        folder = self.work / "live-samples"
        with mock.patch.object(Pull, "read", return_value=("OK", data)) as get:
            sample_lists([url, url], folder, network=True)
            get.assert_called_once_with(url)
        self.assertNotIn(b"cdn.example.org", next(folder.glob("*.json")).read_bytes())
        report = self.build()
        self.assertEqual(report["live_text_ok"], 1)
        self.assertEqual(report["live_shortlist"], 1)
        with self.assertRaises(ValueError):
            ListReader(folder).read(BASE + "video.mp4")

    def test_identical_live_names_and_search_labels(self):
        self.a.save(
            BASE + "third.json", "OK", b(dict(sites=[SITE], lives=[dict(name="直播", url="./other.m3u")]))
        )
        with mock.patch.object(
            Pull, "read", return_value=("OK", b"A,https://cdn.example.org/1\nB,https://cdn.example.org/2")
        ):
            sample_lists([BASE + "public.m3u", BASE + "other.m3u"], self.work / "live-samples", network=True)
        self.build()
        full = json.loads((self.out / "live.json").read_bytes())["lives"]
        self.assertEqual([r["name"] for r in full], ["0001 直播", "0002 直播"])
        self.assertEqual(json.loads((self.out / "live-lite.json").read_bytes())["lives"], full)
        path = self.out / "duo.json"
        content = json.loads(path.read_bytes())
        self.assertIn("搜索命中0", content["urls"][0]["name"])
        content["urls"][0]["name"] = "01 · 1站 · 搜索命中1"
        path.write_bytes(b(content))
        with self.assertRaisesRegex(ValueError, "search badge"):
            check(self.out)

    def test_upstream_outage_stops_and_resume_keeps_history(self):
        client = Pull(self.work / "work")
        base = "https://raw.githubusercontent.com/owner/repo/main/"
        with (
            mock.patch.object(client, "http", return_value=("GATEWAY_ERROR", b"")),
            mock.patch("multi.fetch.time.sleep"),
        ):
            for i in range(7):
                self.assertEqual(client.one(base + f"{i}.json"), "GATEWAY_ERROR")
            with self.assertRaises(ConnectionError):
                client.one(base + "7.json")
            self.assertTrue(client.outage.is_set())
        url = BASE + "error.json"
        self.a.save(url, "GATEWAY_ERROR", observed=int(time.time()) - 240)
        again = Pull(self.work / "work")
        with mock.patch.object(again, "read", return_value=("OK", b(dict(sites=[SITE])))) as io:
            self.assertEqual(again.one(url), "OK")
            self.assertEqual(again.one(url), "CACHED")
            io.assert_called_once()
        self.assertEqual(self.a.record(url)["prior"][0]["status"], "GATEWAY_ERROR")

    def test_host_pauses_follow_metadata_and_resumes(self):
        host = "vod.example.org"
        holds = CyclePauses(self.work, ["manual.example.org"])
        client = Pull(self.work / "catalog", hold=holds)
        client.local.opener = mock.Mock()
        client.local.opener.open.side_effect = HTTPError(API, 503, "pause", {"Retry-After": "7200"}, None)
        self.assertEqual(client.http(API, host), ("HTTP_503", b""))
        for paused in (holds, CyclePauses(self.work)):
            self.assertIn(host, paused)
            self.assertEqual(Pull(self.work / "search", hold=paused).read(API)[0], "HOST_PAUSED")
            self.assertEqual(
                ListReader(self.work / "live-samples", hold=paused).read(API + "tv.txt")[0], "HOST_PAUSED"
            )
        self.assertNotIn("manual.example.org", CyclePauses(self.work))
        self.assertNotIn(host, CyclePauses(self.dir / "other"))

    def test_resume_reuses_workspace_only_on_shared_outage(self):
        seed = self.dir / "input.txt"
        seed.write_text(self.root)
        opts = ["--force", "--seeds", str(seed), "--output", str(self.out), "--outage-retries", "1"]
        with (
            mock.patch("multi.refresh.time.sleep") as wait,
            mock.patch("multi.refresh.update") as run,
            redirect_stdout(StringIO()),
        ):
            run.side_effect = [GatewayOutage(), {"ok": True}]
            main(opts)
            wait.assert_called_once_with(300)
            self.assertEqual(run.call_count, 2)
            work = run.call_args_list[0].args[1]
            self.assertEqual(work, run.call_args_list[1].args[1])
            self.assertFalse(work.exists())
            for error, attempts in ((ValueError, 1), (ConnectionError, 1), (GatewayOutage, 2)):
                run.reset_mock()
                run.side_effect = error
                with self.assertRaises(error):
                    main(opts)
                self.assertEqual(run.call_count, attempts)

    def test_shared_gateway_cooldown(self):
        worker = Pull(self.work / "work")
        gateway = ("GATEWAY_ERROR", b"")
        with mock.patch("multi.fetch.time.monotonic", return_value=1000) as tick:
            for _ in range(24):
                worker.observe("one.example.org", gateway)
            self.assertEqual(worker.gateway_pauses, 0)
            worker.observe("other.example.org", ("HTTP_404", b""))
            for i in range(12):
                worker.observe(f"{i}.example.org", gateway)
            self.assertEqual(worker.gateway_pauses, 1)
            with (
                mock.patch("multi.fetch.time.sleep") as pause,
                mock.patch.object(worker, "http", return_value=("OK", b"")),
            ):
                worker.read("https://codeberg.org/a/b/raw/branch/main/duo.json")
                pause.assert_called_once_with(180)
            tick.return_value = 1200
            for i in range(12):
                worker.observe(f"{i}.example.org", gateway)
            tick.return_value = 1400
            with self.assertRaises(ConnectionError):
                for i in range(12):
                    worker.observe(f"{i}.example.org", gateway)
            self.assertTrue(worker.outage.is_set())

    def test_search_minimal_retention_and_reuse(self):
        site = native(SITE)
        key = site["key"]
        results = {key: dict(status="CATALOG")}
        home = self.work / "search"
        raw = b(dict(list=[dict(vod_name="中国示例", vod_id=123, vod_play_url="sensitive")]))
        with mock.patch.object(Pull, "read", return_value=("OK", raw)) as get:
            for _ in range(2):
                sample({key: site}, results, home, network=True)
            get.assert_called_once_with(search_url(site))
        self.assertEqual(results[key]["search"]["status"], "MATCH")
        self.assertNotIn(b"sensitive", next(home.glob("*.json")).read_bytes())
        summary = self.build()
        self.assertEqual(summary["quick_search_sites"], 1)
        self.assertEqual(summary["search"], {"MATCH": 1})

    def test_same_cycle_gateway_recovery_records_all_checks(self):
        now = int(time.time())
        old = dict(at=now - 190, status="GATEWAY_ERROR")
        error = dict(status="GATEWAY_ERROR", categories=0, items=0)
        self.result.write_bytes(b({"at": old["at"], "url": API, "1": error, "0": error}))
        site = native(SITE)
        key = site["key"]
        url = BASE + "public.m3u"
        for root, target, info in (
            ("search", search_url(site), dict(old, matches=0)),
            ("live-samples", url, dict(old, sample=0)),
        ):
            path = self.work / root
            path.mkdir()
            (path / (digest(target) + ".json")).write_bytes(b(info))

        def fetch(u):
            if u == url:
                return "OK", b"A,https://cdn.example.org/a\nB,https://cdn.example.org/b\n"
            return "OK", b(dict(list=[dict(vod_id=2, vod_name="中国地理")]))

        with mock.patch.object(Pull, "read", side_effect=fetch) as io:
            # Offline passes and a paused host cannot mutate the cached result.
            self.assertEqual(
                catalog.checks({key: site}, self.work / "catalog")[key]["status"], "GATEWAY_ERROR"
            )
            self.assertEqual(
                catalog.checks(
                    {key: site}, self.work / "catalog", network=True, hold=[urlsplit(API).hostname]
                )[key]["status"],
                "GATEWAY_ERROR",
            )
            io.assert_not_called()
            for _ in range(2):
                result = catalog.checks({key: site}, self.work / "catalog", network=True)
                sample({key: site}, result, self.work / "search", network=True)
                sample_lists([url], self.work / "live-samples", network=True)
            self.assertEqual(io.call_count, 3)
        summary = self.build()
        for name in ("catalogue", "search", "live"):
            self.assertEqual(summary[name + "_retries"], 1)
            self.assertEqual(summary[name + "_recoveries"], 1)
        for name in ("live", "native", "probes"):
            self.assertIn("GATEWAY_ERROR", (self.out / ("ledger/" + name + ".csv")).read_text())

    def test_gateway_cooldown_and_single_retry(self):
        folder = self.work / "live-samples"
        url = BASE + "public.m3u"
        with (
            mock.patch.object(Pull, "read", return_value=("GATEWAY_ERROR", b"")) as io,
            mock.patch("multi.fetch.time.time") as clock,
        ):
            for age, calls in [(0, 1), (179, 1), (180, 2), (500, 2)]:
                clock.return_value = 100000 + age
                result = sample_lists([url], folder, network=True)
                self.assertEqual(io.call_count, calls)
            self.assertEqual(len(result[url]["prior"]), 1)
        for state in ("HTTP_429", "HTTP_403", "HTTP_503", "HTTP_451", "TXT", "HOST_PAUSED"):
            (folder / (digest(url) + ".json")).write_bytes(b(dict(at=1, status=state, sample=0)))
            with mock.patch.object(Pull, "read") as io:
                sample_lists([url], folder, network=True)
                io.assert_not_called()

    def test_successful_second_refresh(self):
        self.build()

        def response(_client, url):
            if url == self.root:
                return "OK", b(dict(urls=[dict(url="second.json"), dict(url="another.json")]))
            if url in (BASE + "second.json", BASE + "another.json"):
                return "OK", b(dict(sites=[dict(SITE, name="Updated")]))
            if url == API:
                return "OK", b({"class": [dict(type_id=1, type_name="分类")]})
            if url == search_url(SITE):
                return "OK", b(dict(list=[dict(vod_id=1, vod_name="中国测试")]))
            raise AssertionError("unexpected request")

        with mock.patch.object(Pull, "read", response):
            summary = update(self.out, self.dir / "second", [self.root], network=True)
        self.assertEqual(summary["fresh_sites"], 2)
        self.assertEqual(summary["native_candidates"], 1)
        self.assertEqual(summary["original_lines"], 1)
        self.assertEqual(summary["quick_search_sites"], 1)
        self.assertEqual(summary["changes"]["NEW"], 1)
        self.assertEqual(len((self.out / "ledger/history.jsonl").read_text().splitlines()), 2)
        self.assertEqual(check(self.out), summary)
