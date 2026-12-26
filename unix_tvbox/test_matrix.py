import tempfile
import unittest
from pathlib import Path

from . import checkpoint, history, matrix


class MatrixTests(unittest.TestCase):
    def test_display_rejects_clip_static_and_uncorroborated_status(self):
        play = dict(
            status="RENDERED",
            width=320,
            height=200,
            rendered=36,
            positionMs=1900,
            frames=30,
            movement=26,
            light=28,
        )
        record = dict(
            mode="离线重放",
            planHash="a" * 64,
            adapter="html.public",
            stages=checkpoint.redact(dict(play=play, manifest=dict(status="OK"))),
        )
        self.assertTrue(matrix.rendered(record))
        for field, value in (("mode", "Android 离线接口"), ("adapter", "tool.local"), ("planHash", "")):
            self.assertFalse(matrix.rendered(dict(record, **{field: value})))
        for field, value in (
            ("status", "STATIC_FRAMES"),
            ("light", 0),
            ("movement", 0),
            ("positionMs", 130),
            ("rendered", 1),
            ("width", 0),
        ):
            stages = dict(record["stages"], play=dict(play, **{field: value}))
            self.assertFalse(matrix.rendered(dict(record, stages=stages)))
        self.assertFalse(matrix.rendered(dict(record, stages={"play": play})))

    def test_direct_media_must_have_bytes_resolution_and_moving_frames(self):
        stages = dict(
            play=dict(
                status="RENDERED",
                positionMs=2800,
                width=640,
                height=360,
                frames=68,
                light=68,
                rendered=69,
                movement=19,
            ),
            resolve=dict(status="DIRECT_CANDIDATE"),
            manifest=dict(status="DIRECT", bytes=1105443),
        )
        record = dict(mode="离线重放", adapter="html.public", planHash="a" * 64)
        self.assertTrue(matrix.rendered(dict(record, stages=checkpoint.redact(stages))))
        for change in (
            dict(play=dict(stages["play"], movement=0)),
            dict(resolve=dict(status="NONE")),
            dict(manifest=dict(status="DIRECT")),
            dict(manifest=dict(status="HTTP_503", bytes=1024)),
        ):
            self.assertFalse(matrix.rendered(dict(record, stages=dict(stages, **change))))

    def test_counts_separate_templates_tools_and_sites(self):
        p = dict(
            规则指纹="a" * 64,
            适配方式="html.public",
            首页="OK",
            分类="OK",
            解析="DIRECT_CANDIDATE",
            详情="OK",
            Linux出画="未证实",
            目录调用主机="有",
            最远结果="候选播放地址",
        )
        rows = [
            p,
            p,
            dict(p, 规则指纹="", 最远结果="无草稿"),
            dict(p, 适配方式="tool.local", 最远结果="工具功能"),
        ]
        totals = matrix.summarize(rows)
        self.assertEqual(totals["待适配"], 4)
        self.assertEqual(totals["有规则"], 3)
        self.assertEqual(totals["阶段"]["候选直连"], dict(条目=2, 规则=1))
        self.assertEqual(totals["阶段"]["Linux出画"]["条目"], 0)

    def test_id_hash_and_batch(self):
        with self.assertRaises(ValueError):
            matrix._match({"x": {"资源指纹": "old"}}, "x", "new")
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(ValueError):
                matrix._progress(Path(folder), {"x": {"batch": "../unsafe"}})

    def test_repository_consistency(self):
        root = Path(__file__).resolve().parents[1] / "audit"
        if not (root / matrix.VIEW).exists():
            self.skipTest("No repository snapshot")
        before = (root / history.HISTORY).read_bytes()
        rows = matrix.build(root)
        self.assertEqual(len(rows), len({r["条目ID"] for r in rows}))
        self.assertTrue(all(r["最近记录UTC"] and r["复验记录数"] for r in rows))
        self.assertEqual(history._read(root / matrix.VIEW)[1], rows)
        self.assertEqual(before, (root / history.HISTORY).read_bytes())
