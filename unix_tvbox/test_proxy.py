"""Local playback-path evidence only. No routes, services or plugins are opened."""

import json
import os
import unittest
from pathlib import Path

from audit_tools.stage import inventory
from unix_tvbox import proxy

STREAM = "https://cdn.example.org/demo.m3u8"
LOCAL = "http://127.0.0.1:9978/proxy?do=m3u8&url=https%3A%2F%2Fcdn.example.org%2Fdemo.m3u8"
PAGE = "https://example.org/watch/42"


class ProxyTests(unittest.TestCase):
    def check(self, expected, item=None, urls=(), **kwargs):
        value = proxy.inspect(item or {}, urls, **kwargs)
        self.assertEqual(value["status"], expected)
        self.assertEqual(
            set(value), {"status", "reason", "proxied", "direct", "unknown", "declared", "entryProxy"}
        )
        self.assertNotRegex(json.dumps(value, ensure_ascii=False), r"//|example|127[.]|secret|token")
        return value

    def test_explicit_runtime_routes(self):
        for url in (
            LOCAL,
            "proxy://do=video",
            "http://localhost:9978/proxy?x",
            "http://[::1]/proxy",
            "http://127.0.0.1:9978/proxyM3u8",
        ):
            self.assertEqual(self.check("必须代理", urls=[url, url])["proxied"], 1)
        self.check("存在直连", urls=[STREAM], declared=True)
        self.check("混用", urls=[LOCAL, STREAM])
        self.check("未知", urls=[LOCAL, PAGE])

    def test_player_content_and_arrays(self):
        self.check("必须代理", player=dict(url=LOCAL))
        self.check("存在直连", player=json.dumps(dict(data=dict(url=STREAM))).encode())
        self.check(
            "必须代理",
            player={"playerContent": json.dumps(dict(url=STREAM, playUrl="proxy://do=media&url="))},
        )
        self.check("混用", player=dict(url=json.dumps(["高清", LOCAL, "标清", STREAM])))
        self.check("混用", player=[dict(url=LOCAL), json.dumps(dict(url=STREAM))])
        self.check("未知", player={"url": STREAM, "msg": "error"})
        self.check("未知", player={"url": ["bad", STREAM, "unpaired"]})
        self.check("未知", player="{not-json}")

    def test_webview_not_proxy_or_direct(self):
        for payload in [
            dict(url=PAGE),
            dict(url=STREAM, parse=1),
            dict(url=STREAM, jx="1"),
            dict(url=STREAM, playUrl="https://example.org/parser?url="),
            dict(url="video://" + STREAM),
            dict(url="opaque-id"),
        ]:
            self.check("未知", player=payload)
        self.check("未知", urls=[STREAM], row=dict(stages={"resolve": {"status": "NEEDS_PARSE"}}))

    def test_no_evidence_never_assumes_direct(self):
        for url in (
            "https://example.org/proxy/live.mp4",
            STREAM + "?proxy=1",
            "https://localhost.invalid/proxy",
            "http://localhost:9978/status",
            "https://localhost.example.org/proxy",
            "http://127.0.0.1:9978/index.m3u8",
            "http://localhost:bad/proxy",
            "https://example.org/demo.mp4?token=secret",
            "opaque",
        ):
            self.check("未知", urls=[url])
        self.check("未知", dict(api="https://example.org/api", name="代理站点"))
        self.check("未知", dict(ext={"proxyImg": True, "图片是否需要代理": "1"}))
        self.check(
            "未知",
            dict(
                jar="https://ghproxy.example.org/a.jar",
                ext={"commonConfig": "https://ghproxy.example.org/data.json"},
            ),
        )
        self.check("未知", row={"stages": {"resolve": {"status": "CANDIDATE"}}})
        self.check("未知", row={"jvm": {"resolve": {"status": "CANDIDATE"}}})

    def test_only_capability(self):
        self.check("声明有代理能力", dict(ext='{"config":{"playProxy":1}}'))
        self.check("声明有代理能力", rule={"player": {"proxyLocal": True}})
        self.check("声明有代理能力", rule={"proxy": "http://localhost:9978/proxy"})
        self.check("声明有代理能力", declared=True)
        for disabled in (False, None, 0, "", "0", "off", "False", {"enabled": False}):
            self.check("未知", dict(ext=dict(proxy=disabled)))

    def test_redacted_engine_rows(self):
        row = dict(stages={"resolve": {"status": "OK", "direct": 2}})
        self.assertEqual(self.check("存在直连", row=row)["direct"], 2)
        row["jvm"] = dict(resolve={"status": "CANDIDATE", "proxy": 1})
        self.check("混用", row=row)
        self.check("必须代理", row={"jvm": row["jvm"]})
        self.check("未知", row={"stages": {"resolve": {"status": "OK"}}})

    def test_entry_is_not_media(self):
        self.assertTrue(self.check("声明有代理能力", dict(url=LOCAL), kind="lives")["entryProxy"])
        self.check("存在直连", dict(url=LOCAL), urls=[STREAM], kind="lives")
        self.check("混用", dict(channels=[{"urls": [STREAM, LOCAL]}]), kind="lives")
        self.assertTrue(self.check("不适用", dict(url=LOCAL), row={"kind": "parses"})["entryProxy"])
        self.check("不适用", dict(name="夸克网盘"), urls=[STREAM])
        self.check("不适用", row=dict(excluded="excluded"))

    @unittest.skipUnless(os.getenv("X3_PROXY_SNAPSHOT"), "private reviewed snapshot not supplied")
    def test_snapshot(self):
        work = Path(os.environ["X3_PROXY_SNAPSHOT"])
        declared = proxy.declarations(work)
        sites = {
            sid
            for sid, k, item, _, pkg in inventory(work)
            if k == "sites" and pkg.get("state") in ("DEX", "SCRIPT") and not proxy.drive_class(item)
        }
        self.assertTrue(declared.issubset(sites))
        self.assertEqual(len(declared), 68)


if __name__ == "__main__":
    unittest.main()
