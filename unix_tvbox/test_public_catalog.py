import json
import unittest
from unittest.mock import Mock, patch

from audit_tools.stage import sha

from . import public_catalog as pc
from . import sources, watch
from .http import Failure

BASE = "https://demo.example.org"
LINK = "https://media.example.org/video.mp4"


class CatalogTests(unittest.TestCase):
    def setUp(self):
        p = patch.dict(pc._HOSTS, {k: sha(b"demo.example.org") for k in pc._HOSTS})
        p.start()
        self.addCleanup(p.stop)
        self.client = Mock(online=True)
        self.client.scoped.return_value = self.fetch
        self.got = []
        self.answers = {}

    def fetch(self, url):
        self.got.append(url)
        data = self.answers[url.removeprefix(BASE)]
        if isinstance(data, Failure):
            raise data
        return data.encode() if isinstance(data, str) else json.dumps(data).encode()

    def plugin(self, kind):
        rule = pc.create(kind, BASE)
        self.item = pc.draft(rule, "测试分类")
        self.site = sources.Source("L01-S001", "sites", self.item, "a" * 64)
        sp = pc.spider(self.item, self.client)
        self.client.scoped.assert_called_with({BASE}, web=True)
        self.assertEqual(sp.homeContent(False)["class"], rule["groups"])
        return sp

    def test_bind(self):
        digest = next(iter(pc._ENTRIES))
        source = sources.Source(
            "L01-S001", "sites", dict(api="csp_FirstAid", type=3), digest, dep={"digest": "a" * 64}
        )
        row = dict(
            hash=digest,
            id=source.id,
            dep="a" * 64,
            jvm=dict(home=dict(status="CATEGORIES_ONLY", groups=8)),
            attempts=[dict(stage="category", via="https", host="demo.example.org", count=1)],
        )
        self.assertEqual(pc.compile_rule(source, row), pc.create("FirstAid", BASE))
        for field, value in (("hash", "c" * 64), ("dep", "d" * 64), ("attempts", []), ("jvm", {})):
            self.assertIsNone(pc.compile_rule(source, dict(row, **{field: value})))
        for k in ("background", "package", "search"):
            row["attempts"][0]["stage"] = k
            self.assertIsNone(pc.compile_rule(source, row))

    def test_firstaid(self):
        sp = self.plugin("FirstAid")
        self.answers = {
            "/jijiu": '<main><div class="jj-title-li"><div class="list-br3"><a href="/item/ab.html">学习</a><a href="//other.example.org/a">跳转</a></div></div></main>',
            "/item/ab.html": '<video id="video"><source src="' + LINK + '"></video>',
        }
        rows = sp.categoryContent("jijiu|0", 1, False, {})["list"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(sp.detailContent([rows[0]["vod_id"]])["list"][0]["vod_play_url"], "1$1-1")
        self.assertEqual(sp.playerContent("line1", "1-1", [])["url"], LINK)
        sp.destroy()
        with self.assertRaises(ValueError):
            sp.playerContent("line1", "1-1", [])
        self.assertEqual(watch.play(self.site, self.client, keyword="学习")["status"], "SEARCH_DISABLED")
        self.assertEqual(watch.play(self.site, self.client)["status"], "MEDIA_ORIGIN_REQUIRED")

    def test_tsukimi(self):
        sp = self.plugin("AnimeTsukimi")
        self.answers = {
            "/api/catalog?limit=18&page=1&q=quiz&sort=match": dict(
                items=[dict(id=10, title="Quiz"), dict(id="a/../b", title="Quiz")]
            ),
            "/api/catalog/10": dict(id=10, episodes=2),
            "/api/playback/10?episode=2&source_provider=auto": dict(lines=[dict(url=LINK)]),
        }
        self.assertEqual(len(sp.searchContent("quiz")["list"]), 1)
        sp.detailContent(["10"])
        with self.assertRaises(ValueError):
            sp.playerContent("line1", "1-3", [])
        self.assertEqual(sp.playerContent("line1", "1-2", [])["url"], LINK)
        self.answers["/api/catalog/10"]["id"] = 20
        with self.assertRaises(Failure):
            sp.detailContent(["10"])
        with self.assertRaises(ValueError):
            sp.playerContent("line1", "1-2", [])
        self.assertEqual(len(self.got), 4)

    def test_giri(self):
        sp = self.plugin("AnimeGiri")
        self.answers = {
            "/api.php/Vod/get_list?type_id=2&offset=20&limit=20": dict(
                code=1, info=dict(rows=[dict(vod_id=42, vod_name="新节目")])
            ),
            "/api.php/Vod/get_detail?vod_id=42": dict(
                code=1,
                info=dict(
                    vod_id=42,
                    vod_play_from="一$$$二",
                    vod_play_url="1$http://127.0.0.1/video.mp4$$$2$" + LINK + "#3$" + LINK + "?session=123",
                ),
            ),
        }
        self.assertEqual(sp.categoryContent("2", 2, False, {})["list"][0]["vod_id"], "42")
        self.assertEqual(sp.detailContent(["42"])["list"][0]["vod_play_url"], "1$2-1")
        self.assertEqual(sp.playerContent("line2", "2-1", [])["url"], LINK)
        self.assertEqual(len(self.got), 2)

    def test_fail_closed(self):
        sp = self.plugin("AnimeGiri")
        with self.assertRaises(ValueError):
            sp.detailContent(["92"])
        with self.assertRaises(ValueError):
            sp.searchContent("x&k=2")
        with self.assertRaises(ValueError):
            sp.categoryContent("../2", 1, False, {})
        with self.assertRaises(ValueError):
            pc.spider(dict(self.item, ext=self.item["ext"].replace("get_list", "other")), self.client)
        self.assertEqual(self.got, [])
        self.answers = {"/api.php/Vod/get_list?type_id=2&offset=0&limit=20": Failure("ROBOTS_DENIED")}
        result = watch.play(self.site, self.client)
        self.assertEqual(result["status"], "ROBOTS_DENIED")
        self.assertNotIn("play", result["stages"])
        self.assertEqual(len(self.got), 1)
