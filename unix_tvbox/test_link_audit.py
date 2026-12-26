import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from . import cms, http, player
from . import link_audit as audit
from .sources import Source
from .test_cms import API, HLS, ITEM, body


def site(n=1, **kw):
    return Source(f"L01-S{n:03d}", "sites", dict(dict(type=1, name="测试", api=API), **kw), str(n) * 64)


def clip(n):
    return dict(
        ITEM,
        vod_id=n,
        vod_name=f"自然{n}",
        vod_play_from="hls",
        vod_play_url="正片$" + HLS.replace("index", str(n)),
    )


def request(url, timeout, limit):
    q = parse_qs(urlsplit(url).query)
    if "wd" in q:
        return 200, {}, body(clip(1), clip(2), clip(2))
    if "ids" in q:
        return 200, {}, body(clip(int(q["ids"][0])))
    return 200, {}, b"#EXTM3U\n#EXTINF:1,\npart.ts\n"


class Flow(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        self.net = Mock(side_effect=request)
        self.client = audit.Client(
            self.root / "http", online=True, dns=lambda h: None, delay=0, transport=self.net
        )
        self.check = audit.Check(self.client, {"cdn.example.org"})

    def test_alias_reuses_proof_and_dates(self):
        a = self.check.site(site(), ["自然"])
        b = self.check.site(site(2), ["自然"])
        self.assertEqual(self.net.call_count, 5)
        self.assertEqual(audit.summarize(a)["明文清单"], 2)
        self.assertTrue(all(e["reused"] for e in b["events"]))
        self.assertEqual(audit.stage([site()], [a]), {"sites": []})
        c = audit.Client(self.root / "run2", [self.root / "http"])
        replay = audit.Check(c, {"cdn.example.org"}).site(site(), ["自然"])
        self.assertEqual(audit.summarize(a), audit.summarize(replay))
        self.assertTrue(all(e["reused"] for e in replay["events"]))
        for value in ("https://", "example.org", "自然", "vod_id", "测试"):
            self.assertNotIn(value, json.dumps(a, ensure_ascii=False))

    def test_no_fetch(self):
        for src, status in [
            (site(api="csp_Plugin", type=3), "ADAPTER_REQUIRED"),
            (site(name="夸克网盘"), "DRIVE"),
            (site(api="http://127.0.0.1"), "ADAPTER_REQUIRED"),
            (site(api=API + "?token=example"), "ADAPTER_REQUIRED"),
            (site(header={"Cookie": "abc"}), "ADAPTER_REQUIRED"),
        ]:
            self.assertEqual(self.check.site(src, ["自然"])["status"], status)
        off = self.check.site(site(searchable=0), ["自然", "另一个"])
        self.assertEqual(audit.summarize(off)["搜索状态"], "DISABLED")
        self.assertFalse(self.net.called)

    def test_actual_detail_must_match(self):
        for response in [body(clip(21)), body(dict(clip(1), vod_name="调包"))]:
            fetch = Mock(side_effect=[body(clip(1)), response])
            _, pairs = cms.search_details(site().item, fetch, "自然")
            self.assertEqual(pairs[0][0]["detail"], "DETAIL_MISMATCH")
            self.assertEqual(pairs[0][1], [])
        self.net.side_effect = [(403, {}, b"")]
        row = self.check.site(site(), ["自然", "再次"])
        self.assertEqual(audit.summarize(row)["搜索状态"], "HTTP_403")
        self.assertEqual(self.net.call_count, 1)

    def test_reviewed_unicode_path(self):
        u = HLS.replace("watch", "第01集")
        self.assertEqual(
            player.candidates(
                [u, u, u + "?token=xxx", u.replace("第01集", ".."), u.replace("第01集", "%2f")],
                {"cdn.example.org"},
            ),
            [u],
        )

    def test_unrelated_home_title(self):
        self.net.side_effect = [(200, {}, body(clip(1)))]
        row = self.check.site(site(), ["其他"])
        self.assertEqual(audit.summarize(row)["搜索状态"], "NO_MATCH")
        self.assertEqual(self.net.call_count, 1)

    def test_candidate_needs_two_displays(self):
        def render(url, fetch, **kw):
            points = [
                dict(
                    status="OK", ptsAdvanced=True, frames=12, distinctFrames=12, width=120, height=80, index=i
                )
                for i in [0, 2]
            ]
            points[0]["display"] = dict(status="RENDERED")
            return dict(
                mediaHash=audit.sha(url.encode()),
                manifest=dict(status="OK"),
                moving=2,
                rendered=True,
                points=points,
            )

        src = site(type=3, api="csp_HBcms10CAT", ext=API)
        with patch.object(audit, "sample", side_effect=render):
            a = self.check.site(src, ["自然"])
            b = self.check.site(site(2), ["自然"])
        draft = audit.stage([src, site(2)], [a, b])
        self.assertEqual(len(draft["sites"]), 1)
        one = draft["sites"][0]
        self.assertEqual((one["type"], one["api"]), (1, API))
        self.assertFalse(set(one) & {"jar", "ext", "spider"})
        for field, value in [("proxy", "必须代理"), ("queries", [])]:
            self.assertEqual(audit.stage([src], [dict(a, **{field: value})]), {"sites": []})
        bad = copy.deepcopy(a)
        bad["queries"][0]["titles"][0]["attempts"][0]["points"][0]["display"]["status"] = "STATIC_FRAMES"
        self.assertEqual(audit.stage([src], [bad]), {"sites": []})
        with self.assertRaises(ValueError):
            audit.stage([src], [b])

    def test_retry_only_transient(self):
        for code in (403, 503):
            first = audit.Client(
                self.root / str(code),
                online=True,
                transport=Mock(return_value=(code, {}, b"")),
                dns=lambda h: None,
                delay=0,
            )
            with self.assertRaises(http.Failure):
                first.get(API)
            next_client = audit.Client(
                self.root / f"new-{code}",
                [first.cache],
                retry=True,
                online=True,
                transport=self.net,
                dns=lambda h: None,
                delay=0,
            )
            if code == 403:
                with self.assertRaisesRegex(http.Failure, "HTTP_403"):
                    next_client.get(API)
                self.assertFalse(self.net.called)
            else:
                self.assertTrue(next_client.get(API))
                self.assertEqual(self.net.call_count, 1)
