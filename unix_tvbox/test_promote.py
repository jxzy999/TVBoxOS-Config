"""Offline publication checks. All remote operations are mocked."""

import unittest
from unittest.mock import patch

from . import promote as p


class PromotionTests(unittest.TestCase):
    def setUp(self):
        self.site = dict(
            key="x3_L05-S010",
            type=0,
            name="测试",
            api="https://example.org/cms",
            searchable=0,
            quickSearch=0,
            filterable=0,
        )
        original = p.encode(dict(sites=[], lives=[{"name": "测试"}], flags=["a"]))
        self.files = {
            "config.json": original,
            "sites.json": original,
            "duo.json": p.encode({"urls": [{"url": p.TARGET}]}),
            "discovery.m3u": b"unmodified",
        }

    def test_idempotent_append_preserves_other_content(self):
        updated, keys = p.append(self.files, [self.site])
        self.assertEqual(keys, [self.site["key"]])
        self.assertEqual(updated["config.json"], updated["sites.json"])
        self.assertEqual(updated["discovery.m3u"], self.files["discovery.m3u"])
        self.assertEqual(updated["duo.json"], self.files["duo.json"])
        self.assertEqual(p.append(updated, [self.site]), (updated, []))
        with self.assertRaises(ValueError):
            p.append(updated, [dict(self.site, key="other")])
        with self.assertRaises(ValueError):
            p.append(updated, [dict(self.site, api="https://example.org/other")])

    def test_refuses_changed_entry_or_alias(self):
        for key in ("duo.json", "sites.json"):
            with self.assertRaises(ValueError):
                p.append({**self.files, key: p.encode(dict(urls=[{"url": "other"}]))}, [self.site])

    def test_evidence_and_minimal_public_fields(self):
        play = dict(status="OK", frames=10, distinctFrames=5, ptsAdvanced=True)
        stages = dict(
            home={"status": "OK"},
            detail={"status": "OK"},
            resolve={"status": "OK", "direct": 1},
            play=play,
            manifest={"status": "OK"},
        )
        row = dict(
            hash="h",
            kind="sites",
            name="测试",
            adapter="CMS",
            route="样本直连出帧",
            stages=stages,
            proxy=dict(status="存在直连", proxied=0, direct=1, unknown=0, declared=False, entryProxy=False),
            samples=[dict(mediaHash="a" * 64, play=play, manifest=stages["manifest"])],
        )
        with patch.dict(p.APPROVED, {"L05-S010": p.digest(self.site["api"].encode())}):
            self.assertEqual(
                p._verified(dict(self.site, categories=["test"]), "L05-S010", "h", row), self.site
            )
            for change in (
                dict(hash="old"),
                dict(samples=[]),
                dict(proxy=dict(row["proxy"], proxied=1)),
                dict(stages=dict(stages, play=dict(play, frames=0))),
            ):
                with self.assertRaises(ValueError):
                    p._verified(self.site, "L05-S010", "h", dict(row, **change))

    def test_wrong_remote_stops_before_contact(self):
        with patch.object(p, "_git", return_value=b"https://example.org/user/repo.git") as git:
            with self.assertRaises(ValueError):
                p._tip()
            self.assertTrue(all(call.args[0] == "remote" for call in git.call_args_list))

    def test_preview_and_race_guard(self):
        tree = {name: str(i).encode() for i, name in enumerate(self.files)}
        with (
            patch.object(p, "select", return_value=[self.site]),
            patch.object(p, "_tip") as tip,
            patch.object(p.git_publish, "_read_tree", return_value=tree),
            patch.object(p, "_git", side_effect=[b"", *self.files.values()]),
            patch.object(p.git_publish, "publish", return_value={}) as publish,
        ):
            tip.side_effect = ["initial", "new"]
            p.promote(None, None, [])
            self.assertTrue(publish.call_args.kwargs["dry_run"])
            with self.assertRaises(ValueError):
                publish.call_args.kwargs["validate_previous"](self.files["config.json"])

    def test_accept_both_key_forms_and_keep_live_sites(self):
        new = dict(
            self.site,
            key="x3_cms_0123456789abcdef",
            name="新站",
            type=1,
            api="https://example.org/new",
            searchable=1,
            quickSearch=1,
        )
        previous, _ = p.append(self.files, [self.site])
        tree = {name: str(i).encode() for i, name in enumerate(previous)}
        for push in (False, True):
            with (
                patch.object(p, "_tip", return_value="tip"),
                patch.object(p.git_publish, "_read_tree", return_value=tree),
                patch.object(p, "_git", side_effect=[b"", *previous.values()]),
                patch.object(p.git_publish, "publish", return_value={}) as publish,
            ):
                result = p.promote_sites([self.site, new, dict(new)], push=push)
                self.assertEqual(result["added"], [new["key"]])
                self.assertEqual(publish.call_args.kwargs["dry_run"], not push)
                publish.call_args.kwargs["validate_previous"](previous["config.json"])
                files = publish.call_args.args[0]
                self.assertEqual(files, p.append(previous, [new])[0])
                self.assertEqual(p.append(files, [self.site, new]), (files, []))

    def test_reject_unsafe_sites_before_remote_access(self):
        changes = [
            dict(ext={}),
            dict(jar="https://example.org/a.jar"),
            dict(type=3),
            dict(type=True),
            dict(searchable=-1),
            dict(quickSearch="1"),
            dict(searchable=False),
            dict(filterable=1),
            dict(filterable=False),
            dict(name="网盘资源"),
            dict(name=""),
            dict(name="token=private"),
            dict(api="https://pan.quark.cn/video"),
            dict(api="http://127.0.0.1/"),
            dict(api="https://example.org/api?token=private"),
            dict(key="x3_L5-S013"),
            dict(key="x3_L05-S0000"),
            dict(key="x3_L０５-S013"),
            dict(key="x3_cms_0123456789abcdeF"),
            dict(key="x3_cms_0123456789abcde"),
            dict(key=None),
        ]
        inputs = [[dict(self.site, **change)] for change in changes]
        inputs.extend(
            [
                None,
                self.site,
                [None],
                [{k: v for k, v in self.site.items() if k != "type"}],
                [self.site, dict(self.site, api="https://example.org/other")],
                [self.site, dict(self.site, key="x3_L13-S100")],
            ]
        )
        with patch.object(p, "_tip") as tip:
            for sites in inputs:
                with self.subTest(sites=sites), self.assertRaises(ValueError):
                    p.promote_sites(sites)
            with self.assertRaises(ValueError):
                p.promote_sites([self.site], push="false")
            tip.assert_not_called()

    def test_unchanged_or_conflicting_live_site(self):
        previous, _ = p.append(self.files, [self.site])
        tree = {name: str(i).encode() for i, name in enumerate(previous)}
        with (
            patch.object(p, "_tip", return_value="tip"),
            patch.object(p.git_publish, "_read_tree", return_value=tree),
            patch.object(p, "_git", side_effect=[b"", *previous.values()] * 2),
            patch.object(p.git_publish, "publish", return_value={"changed": False}) as publish,
        ):
            result = p.promote_sites([self.site])
            self.assertEqual(result["added"], [])
            self.assertFalse(result["changed"])
            self.assertTrue(publish.call_args.kwargs["dry_run"])
            self.assertEqual(publish.call_args.args[0], previous)
            with self.assertRaises(ValueError):
                p.promote_sites([dict(self.site, name="冲突")])
            publish.assert_called_once()


class ManagedRevisionTest(unittest.TestCase):
    def test_update_only_the_same_managed_api(self):
        api = "https://example.org/vod"
        site = dict(
            key="x3_cms_" + p.digest(api.encode())[:16],
            type=1,
            api=api,
            name="旧名称",
            searchable=0,
            quickSearch=0,
            filterable=0,
        )
        raw = p.encode({"sites": [site], "lives": []})
        files = {"config.json": raw, "sites.json": raw, "duo.json": p.encode({"urls": [{"url": p.TARGET}]})}
        revised = dict(site, name="新名称")
        updated, added = p.append(files, [revised], allow_managed_update=True)
        self.assertEqual(added, [])
        self.assertEqual(updated["config.json"], p.encode({"sites": [revised], "lives": []}))
        with self.assertRaises(ValueError):
            p.append(files, [dict(revised, api=api + "/replaced")], allow_managed_update=True)
