"""Synthetic X3 native-query regression tests. No network or raw snapshots."""

import json
import unittest
from unittest.mock import Mock

from unix_tvbox.http import Failure
from unix_tvbox.x3_wire import check

API = "https://cms.example.org/api.php/provide/vod/"
SITE = dict(type=1, api=API, key="x3_example", name="Test", searchable=0, quickSearch=0, filterable=0)
CLASSES = [
    {"type_id": 1, "type_name": "电影"},
    {"type_id": 6, "type_name": "动作片"},
]
ROWS = [
    dict(
        vod_id=i,
        vod_name="影片" + str(i),
        type_name="动作片",
        vod_play_from="main",
        vod_play_url="片段$https://video.example.org/index.m3u8",
    )
    for i in [42, 33]
]


def body(rows=ROWS, groups=CLASSES):
    return json.dumps({"class": groups, "list": rows}).encode()


class NativeTests(unittest.TestCase):
    def test_original_query_and_empty_f_are_preserved(self):
        fetch = Mock(side_effect=[body(), body(), body(ROWS[:1]), body([]), body()])
        result = check(dict(SITE, api=API + "?ac=list"), fetch)
        self.assertEqual(result["status"], "OK")
        self.assertEqual(result["checks"], 5)
        self.assertEqual(result["batch"]["matched"], 2)
        self.assertEqual(result["category"]["attempts"], [0, 2])
        self.assertEqual(
            [call.args[0] for call in fetch.call_args_list],
            [
                API + "?ac=list",
                API + "?ac=list&ac=detail&ids=42%2C33",
                API + "?ac=list&ac=detail&ids=42",
                API + "?ac=list&ac=detail&t=1&pg=1&f=",
                API + "?ac=list&ac=detail&t=6&pg=1&f=",
            ],
        )
        self.assertNotIn("://", json.dumps(result))
        self.assertNotIn("影片", json.dumps(result, ensure_ascii=False))

    def test_empty_category_is_nonfatal_and_single_skip_is_explicit(self):
        fetch = Mock(side_effect=[body(), body(), body([]), body([])])
        result = check(SITE, fetch, skip_detail=True)
        self.assertEqual(result["status"], "OK")
        self.assertEqual(result["detail"]["status"], "PREVIOUSLY_CHECKED")
        self.assertEqual(result["category"]["status"], "EMPTY")
        self.assertIn("CATEGORY_UNCONFIRMED", result["notes"])
        self.assertEqual(fetch.call_count, 4)

    def test_xml_one_item_reuses_the_batch_for_single_detail(self):
        raw = (
            b'<rss><class><ty id="1">Film</ty></class><list><video>'
            b"<id>2</id><name>Example</name><type>Film</type>"
            b'<dl><dd flag="line">Play$https://video.example.org/movie.mp4</dd></dl>'
            b"</video></list></rss>"
        )
        fetch = Mock(return_value=raw)
        result = check(dict(SITE, type=0), fetch)
        self.assertEqual(result["status"], "OK")
        self.assertEqual(result["checks"], 3)
        self.assertEqual(
            [call.args[0] for call in fetch.call_args_list],
            [API, API + "?ac=videolist&ids=2", API + "?ac=videolist&t=1&pg=1&f="],
        )

    def test_unexpected_catalogue_cannot_pass(self):
        for responses, status in [
            ([body([])], "HOME_EMPTY"),
            ([body(), body(ROWS[:1])], "BATCH_MISMATCH"),
            ([body(), body(), body(ROWS[1:])], "DETAIL_MISMATCH"),
            (
                [body(), body(), body([dict(ROWS[0], vod_play_url="proxy://example")])],
                "DETAIL_NO_DIRECT_REFERENCE",
            ),
            ([body(), Failure("HTTP_403")], "BATCH_HTTP_403"),
            ([body(), ValueError("private URL")], "BATCH_INVALID_DATA"),
            ([body(), body(), body(ROWS[:1]), Failure("HTTP_429")], "CATEGORY_HTTP_429"),
        ]:
            with self.subTest(status=status):
                fetch = Mock(side_effect=responses)
                result = check(SITE, fetch)
                self.assertEqual(result["status"], status)
                self.assertEqual(fetch.call_count, len(responses))
                self.assertNotIn("private", json.dumps(result))

    def test_excluded_entries_are_never_requested(self):
        fetch = Mock()
        for changes in (
            dict(type=3),
            dict(type=4),
            dict(categories=["Movies"]),
            dict(api="http://127.0.0.1/"),
            dict(api=API + "?token=x"),
            dict(name="网盘"),
        ):
            self.assertEqual(check(dict(SITE, **changes), fetch)["status"], "UNSUPPORTED")
        fetch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
