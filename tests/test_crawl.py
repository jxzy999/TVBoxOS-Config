"""Exercise discovery against local pages and a real, temporary SQLite catalog."""

import tempfile
import unittest
from unittest.mock import Mock, call, patch

from discovery.catalog import Catalog, category_id, stable_id
from discovery.crawl import Settings, sync
from discovery.network import Client


SITE = "https://video.example"
CDN = "https://media.example"
ART = "https://images.example"
OTHER = "https://other.example"
ROOT = SITE + "/"
MOVIE = CDN + "/film.mp4?quality=hd"
NOW = 1_800_000_000
DAY = 86400


def settings(**changes):
    options = dict(base_url="http://192.168.1.5:8787/", origins=[SITE, CDN, ART], seeds=[ROOT])
    options.update(changes)
    return Settings(**options)


def page(html, url=ROOT):
    return html.encode(), url, "text/html"


class CrawlTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.client = Client(settings().origins, delay=0)
        self.client.get = Mock(return_value=page(f'<video src="{MOVIE}"></video>'))
        self.client.probe = Mock(return_value=True)
        self.catalog = Catalog(self.tmp.name, self.client)
        clock = patch("discovery.crawl.time.time", return_value=NOW)
        self.clock = clock.start()
        self.addCleanup(clock.stop)
        requests = patch("discovery.network._request", side_effect=AssertionError("unexpected network call"))
        requests.start()
        self.addCleanup(requests.stop)

    def test_settings(self):
        self.assertEqual(settings().base_url, "http://192.168.1.5:8787")
        for changes in (dict(base_url="http://0.0.0.0:9000"), dict(base_url=SITE + "/watch"),
                        dict(seeds=[]), dict(origins="*"), dict(queries=[" "]),
                        dict(queries=["nature"], providers=[]), dict(providers=["unknown"]),
                        dict(max_pages=0), dict(max_depth=-1), dict(max_probes=True),
                        dict(delay=-1), dict(interval=59), dict(retain_days=0)):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                settings(**changes)

    def test_reviewed_direct_seed_attribution(self):
        config = settings(seeds=[MOVIE], seed_labels={MOVIE: {"title": "Official video",
                                                              "category": "Official provider"}})
        result = sync(config, self.catalog)
        self.assertEqual(result["verified"], 1)
        self.client.get.assert_not_called()
        item = self.catalog.read()[1][0]
        self.assertEqual((item["title"], item["category"]), ("Official video", "Official provider"))
        with self.assertRaises(ValueError):
            settings(seeds=[MOVIE], seed_labels={OTHER + "/a.mp4": {"title": "Unapproved"}})

    def test_discover_after_redirect_and_deduplicate_across_pages(self):
        final = SITE + "/shows/index"
        self.client.get.side_effect = [
            page(f"""<title>  A    film  </title><video src="{MOVIE}#t=2" poster="a.jpg"></video>
                  <a href="next"></a><a href="{OTHER}/review"></a>
                  <video src="{OTHER}/skip.mp4"></video>""", final),
            page(f"""<a href="/">Home</a><video src="{MOVIE}"></video>
                  <video src="b.m3u8" poster="{OTHER}/cover.jpg"></video>""", SITE + "/shows/next")
        ]
        result = sync(settings(seeds=[ROOT, ROOT + "#again"]), self.catalog)
        self.assertEqual(self.client.get.call_args_list, [call(ROOT), call(SITE + "/shows/next")])
        self.assertEqual(self.client.probe.call_args_list, [call(MOVIE), call(SITE + "/shows/b.m3u8")])
        self.assertEqual(result["statuses"], {"html": 2, "verified": 2, "review": 1, "review-media": 1})
        version, items = self.catalog.read()
        self.assertEqual((version, result["total"]), (result["version"], 2))
        self.assertEqual(items[0], dict(id=stable_id(MOVIE), title="A film", checked=NOW,
                                        source=final, category="video.example", description="",
                                        url=MOVIE, cover=SITE + "/shows/a.jpg"))
        self.assertEqual(items[1]["cover"], "")
        self.assertTrue(0 < int(category_id(items[0]["category"])) < 2**31)

    @patch("discovery.crawl.network.search")
    def test_search_results_require_approval_even_after_provider_errors(self, search):
        search.side_effect = [OSError("timeout"), [OTHER + "/show", ROOT + "#hit"],
                              ValueError("missing key"), [ROOT, "file:///ignored", "http://["]]
        result = sync(settings(seeds=[], queries=["音乐", "自然"], providers=["peertube", "brave"]),
                      self.catalog)
        self.assertEqual(search.call_args_list, [call(q, p) for q in ["音乐", "自然"]
                                               for p in ["peertube", "brave"]])
        self.assertEqual(result["search_errors"], 2)
        self.client.get.assert_called_once_with(ROOT)
        self.assertEqual(result["verified"], 1)
        self.assertEqual(result["statuses"]["review"], 1)
        candidates = [r["url"] for r in self.catalog.report() if r["status"] == "review"]
        self.assertEqual(candidates, [OTHER + "/show"])

    def test_breadth_first_with_separate_page_and_probe_budgets(self):
        self.client.get.side_effect = [
            page('<a href="/a"></a><a href="/b"></a><a href="/c"></a>'),
            page('<a href="/nested"></a><video src="/a.mp4"></video>', SITE + "/a"),
            page('<video src="/b.mp4"></video><video src="/c.mp4"></video>', SITE + "/b"),
        ]
        self.client.probe.side_effect = [False, True]
        result = sync(settings(max_pages=3, max_probes=2), self.catalog)
        self.assertEqual(self.client.get.call_args_list, [call(ROOT), call(SITE + "/a"), call(SITE + "/b")])
        self.assertEqual((result["pages"], result["probes"], result["deferred"]), (3, 2, 1))
        self.assertEqual([item["url"] for item in self.catalog.read()[1]], [SITE + "/b.mp4"])

    def test_depth_budget_allows_media_on_last_page(self):
        self.client.get.side_effect = [page('<a href="/second"></a>'),
                                       page(f'<a href="/third"></a><video src="{MOVIE}"></video>')]
        result = sync(settings(max_depth=1), self.catalog)
        self.assertEqual((result["pages"], result["verified"]), (2, 1))

    def test_invalid_candidates_and_individual_request_failures(self):
        self.client.get.side_effect = [
            ValueError("robots"), OSError("timeout"),
            page("".join(f'<video src="/{path}"></video>' for path in
                         ["bad.webm", "bad.mp4?x=$", "bad.mp4?x=|", "a.mp4", "b.mp4", "good.m3u8"]))
        ]
        self.client.probe.side_effect = [ValueError("redirect"), OSError("offline"), True]
        result = sync(settings(seeds=[ROOT, SITE + "/two", SITE + "/three"]), self.catalog)
        self.assertEqual(result["statuses"], {"unavailable": 2, "html": 1, "unsupported": 3,
                                             "probe-failed": 2, "verified": 1})
        self.assertEqual(result["probes"], 3)
        self.assertEqual(self.catalog.read()[1][0]["url"], SITE + "/good.m3u8")

    def test_empty_and_failed_refreshes_preserve_last_good_release(self):
        self.assertEqual(self.catalog.read(), (0, []))
        first = sync(settings(), self.catalog)
        self.clock.return_value = NOW + 30 * DAY
        self.client.get.side_effect = [OSError("offline"), page("broken"), page(f'<video src="{MOVIE}">')]
        self.client.probe.return_value = False
        for _ in range(3):
            result = sync(settings(), self.catalog)
            self.assertEqual((result["version"], result["total"], result["verified"]),
                             (first["version"], 1, 0))
        self.assertEqual(len(self.catalog.history()), 1)
        record = next(r for r in self.catalog.report() if r["url"] == MOVIE)
        self.assertEqual((record["status"], record["first_seen"], record["last_seen"]),
                         ("probe-failed", NOW, self.clock.return_value))

    def test_partial_refresh_retains_recent_items_and_expires_stale_ones(self):
        sync(settings(), self.catalog)
        self.clock.return_value = NOW + DAY
        self.client.get.return_value = page('<video src="/second.mp4"></video>')
        self.assertEqual(sync(settings(retain_days=1), self.catalog)["total"], 2)
        self.clock.return_value += 1
        self.client.get.return_value = page('<video title="Updated" src="/second.mp4"></video>')
        self.assertEqual(sync(settings(retain_days=1), self.catalog)["total"], 1)
        self.assertEqual(self.catalog.read()[1][0]["title"], "Updated")

    def test_rollback_is_persistent_and_rejects_stale_publish(self):
        first = sync(settings(), self.catalog)["version"]
        self.client.get.return_value = page('<video src="/other.mp4"></video>')
        second = sync(settings(), self.catalog)["version"]
        snapshots = self.catalog.read(second)[1]
        self.catalog.rollback(first)
        reopened = Catalog(self.tmp.name, self.client)
        self.assertEqual(reopened.read(), self.catalog.read(first))
        self.assertEqual([(v["id"], v["active"]) for v in reopened.history()], [(second, 0), (first, 1)])
        with self.assertRaises(ValueError):
            self.catalog.publish(snapshots, second)
        with self.assertRaises(ValueError):
            self.catalog.rollback(second + 1)
        self.assertEqual(self.catalog.read()[0], first)

    def test_revoking_source_media_or_cover_also_filters_older_versions(self):
        self.client.get.return_value = page(f'<video src="{MOVIE}" poster="{ART}/cover.jpg"></video>')
        version = sync(settings(), self.catalog)["version"]
        self.assertEqual(len(self.catalog.read()[1]), 1)
        for denied in settings().origins:
            with self.subTest(denied=denied):
                client = Client([origin for origin in settings().origins if origin != denied])
                revoked = Catalog(self.tmp.name, client)
                self.assertEqual(revoked.read(), (version, []))
                self.assertEqual(revoked.read(version), (version, []))
                with self.assertRaises(ValueError):
                    revoked.rollback(version)

    def test_release_limit_prunes_oldest_version(self):
        first = sync(settings(), self.catalog)["version"]
        version, items = self.catalog.read()
        for _ in range(30):
            version = self.catalog.publish(items, version)
        self.assertEqual(len(self.catalog.history()), 30)
        self.assertEqual(self.catalog.read(), (version, items))
        with self.assertRaises(ValueError):
            self.catalog.rollback(first)
