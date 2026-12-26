"""Offline selector tests. Set X3_JS_SNAPSHOT for the optional private AST test."""

import hashlib
import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from unix_tvbox import js


class RuleTests(unittest.TestCase):
    def run_rule(self, sid, responses, word="自然", **settings):
        calls = []

        def fetch(url):
            calls.append(url)
            value = responses[len(calls) - 1]
            if isinstance(value, Exception):
                raise value
            return value.encode() if isinstance(value, str) else json.dumps(value).encode()

        kind, _ = js._SITES[sid]
        site = dict(type=3, api="fixture", **settings)
        digest = hashlib.sha256(json.dumps(["fixture", None]).encode()).hexdigest()
        with (
            patch.dict(js._SITES, {sid: (kind, digest)}),
            patch.object(js, "_menu", return_value={"groups": 3}),
        ):
            stages, links = js.probe(sid, site, fetch, word, Path("."))
        self.assertEqual(len(calls), len(responses))
        for url in calls:
            self.assertTrue(js.public_url(url))
            self.assertIn(urlsplit(url).hostname, js.hosts_for(sid))
            self.assertNotIn(url, links)
        self.assertEqual(tuple(stages), ("home", "category", "search", "detail", "resolve"))
        for stage in stages.values():
            self.assertRegex(stage["status"], r"^[A-Z0-9_]+$")
            self.assertTrue(all(type(v) is int for k, v in stage.items() if k != "status"))
        return stages, links, calls

    def test_changed_site_drive_and_missing_snapshot_fail_closed(self):
        stages, _ = js.probe("L05-S017", {"type": 3}, self.fail, "词", Path("."))
        self.assertEqual(stages["home"]["status"], "SITE_CHANGED")
        self.assertEqual(self.run_rule("L05-S017", [], name="网盘")[0]["home"]["status"], "EXCLUDED")
        self.assertEqual(self.run_rule("L05-S017", [], token="x")[0]["home"]["status"], "AUTH_EXCLUDED")
        self.assertFalse(js.hosts_for("other"))

    def test_no_signature_or_post(self):
        for sid, status in [("L05-S005", "SIGNED_REQUEST_REQUIRED"), ("L13-S100", "POST_REQUIRED")]:
            s, links, _ = self.run_rule(sid, [])
            self.assertEqual((s["home"]["classes"], s["category"]["status"], links), (3, status, []))

    def test_youku_detail_and_search(self):
        rows = [
            {"title": "自然", "videoLink": "/id_show1.html"},
            {"title": "自然", "videoLink": "/id_show1.html"},
        ]
        search = {"commonData": {"showId": "b", "titleDTO": {"displayName": "自然"}}}
        for sid in ("L05-S017", "L13-S101"):
            s, links, calls = self.run_rule(
                sid,
                [
                    {"data": {"filterData": {"listData": rows}}},
                    {"pageComponentList": [search]},
                    {"sourceName": "优酷", "serisesList": [{"videoId": "x=="}, {"videoId": "../bad"}]},
                ],
            )
            self.assertEqual(parse_qs(urlsplit(calls[1]).query)["keyword"], ["自然"])
            self.assertIn("showIds=show1", calls[2])
            self.assertEqual([s[k]["count"] for k in ("category", "search", "detail")], [1, 1, 1])
            self.assertEqual(
                (s["resolve"]["status"], links), ("NEEDS_PARSE", ["https://v.youku.com/v_show/id_x==.html"])
            )

    def test_mgtv_search_only_and_page_scope(self):
        hit = dict(source="imgo", title="自然", url="/b/9/123.html")
        s, links, calls = self.run_rule(
            "L13-S103",
            [
                {"data": {"hitDocs": []}},
                {"data": {"contents": [dict(type="media", data=[hit])]}},
                {"data": {"list": [dict(url="/b/9/123.html"), dict(url="//other.example.org/video.html")]}},
            ],
        )
        self.assertEqual(s["category"]["status"], "EMPTY")
        self.assertIn("video_id=123", calls[2])
        self.assertEqual(links, ["https://www.mgtv.com/b/9/123.html"])

    def test_qq_static_card_only(self):
        card = '<li class="list_item"><a data-float="c1"><img alt="自然"></a></li>'
        s, links, _ = self.run_rule(
            "L05-S018",
            [
                "<script>" + card + "</script>",
                card,
                dict(c=dict(title="自然", video_ids=["v", "bad/vid"])),
            ],
        )
        self.assertEqual(s["home"]["count"], 0)
        self.assertEqual(links, ["https://v.qq.com/x/cover/c1/v.html"])

    def test_iqiyi_no_credentials(self):
        s, links, _ = self.run_rule("L13-S102", [dict(data=dict(list=[dict(albumId=27, name="自然")]))])
        self.assertEqual((s["category"]["count"], s["detail"]["status"], links), (1, "AUTH_QUERY_FIELD", []))

    def test_btime_no_secret_token_or_drive_candidates(self):
        for link in (
            "https://cdn.example.org/ok.mp4",
            "https://cdn.example.org/ok.mp4?token=x",
            "https://pan.quark.cn/file.mp4",
            "http://localhost/a.mp4",
            "https://cdn.example.org/song/a.mp4",
        ):
            s, links, _ = self.run_rule(
                "L13-S108",
                [
                    dict(data=dict(list=[dict(gid="x", data=dict(title="自然"))])),
                    dict(data=dict(video_stream=[dict(stream_url=link)])),
                ],
            )
            self.assertEqual(s["detail"]["status"], "LOCAL_DETAIL")
            self.assertEqual(links, [link] if link == "https://cdn.example.org/ok.mp4" else [])
            self.assertEqual(s["resolve"]["direct"], len(links))

    def test_txb_select_stories_only(self):
        s, links, calls = self.run_rule(
            "L07-S043",
            [
                '<div class="list-box pic-list"><div class="items"><a href="/play/2"><span class="text">儿歌</span></a></div></div>',
                dict(data=dict(items=[dict(video_id=7, name="故事")])),
                '<div id="videoWrap" video-src="//cdn.example.org/ok.mp4"></div>',
            ],
        )
        self.assertEqual((s["home"]["count"], s["search"]["status"]), (0, "DISABLED"))
        self.assertIn("typeId=3", calls[1])
        self.assertTrue(calls[2].endswith("/play/7"))
        self.assertEqual(links, ["https://cdn.example.org/ok.mp4"])

    def test_live_pages_only(self):
        huya = dict(data=dict(datas=[dict(profileRoom=42, introduction="测试")]))
        douyu = dict(list=[dict(rid=42, roomName="测试")])
        for sid, replies, host in [
            ("L07-S033", [huya, huya], "huya"),
            ("L07-S034", [dict(data=[douyu]), dict(data=douyu)], "douyu"),
        ]:
            s, links, _ = self.run_rule(sid, replies)
            self.assertEqual((s["home"]["count"], s["resolve"]["direct"]), (1, 0))
            self.assertEqual(links, [f"https://m.{host}.com/42"])

    def test_no_dynamic_paths_or_auth_retries(self):
        s, _, _ = self.run_rule(
            "L13-S103", [dict(data=dict(hitDocs=[dict(playPartId="../node", title="自然")]))], "a&key=x"
        )
        self.assertEqual(s["detail"]["status"], "NO_ID")
        blocked = RuntimeError("private")
        blocked.status = "HTTP_403"
        s, _, _ = self.run_rule("L05-S018", [blocked])
        self.assertEqual(s["category"]["status"], "SKIPPED")
        self.assertNotIn("private", json.dumps(s))

    @unittest.skipUnless(os.getenv("X3_JS_SNAPSHOT"), "private reviewed snapshot not supplied")
    def test_snapshot(self):
        from audit_tools.stage import inventory

        root = Path(os.environ["X3_JS_SNAPSHOT"])
        result = {}
        for sid, _, site, _, _ in inventory(root):
            if sid in js.HOSTS_BY_SID:
                result[sid] = js.probe(sid, site, lambda url: b"{}", "自然", root)[0]
        self.assertEqual(len(result), 14)
        self.assertEqual(sum(s["home"].get("classes", 0) for s in result.values()), 103)
        self.assertEqual(result["L14-S092"]["home"]["status"], "RULE_AST_ERROR")


if __name__ == "__main__":
    unittest.main()
