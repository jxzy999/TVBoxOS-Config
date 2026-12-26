import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from . import dex_archive, history, linux_probe, logic, package_origin, runtime
from .sources import Source


class LinuxProbe(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.addCleanup(self.t.cleanup)
        self.root = Path(self.t.name)
        self.sid = "L04-S001"
        self.site = Source(
            self.sid, "sites", dict(api="csp_Market", ext="private"), "1" * 64, dep={"digest": "2" * 64}
        )
        self.profile = "3" * 64
        self.record = dict(
            id=self.sid,
            hash=self.site.digest,
            dep=self.site.dep["digest"],
            profile=self.profile,
            at="2026-12-26T10:01:00Z",
            start="2026-12-26T10:00:58Z",
            ms=2000,
            jvm={"error": "TIMEOUT"},
        )

    def test_report_is_bounded(self):
        raw = dict(
            error="error unknown",
            extra="https://example.org/",
            missingApi="android.app.Dialog?token=1",
            component="ANDROID_API",
            detail=dict(status="ROWS", episodes=4, count=-2),
        )
        self.assertEqual(
            runtime.clean(json.dumps(raw)),
            dict(error="GUEST_ERROR", component="ANDROID_API", detail=dict(status="ROWS", episodes=4)),
        )
        self.assertFalse(linux_probe._data(self.site, True).get("ext"))
        self.assertEqual(linux_probe._data(self.site, False)["ext"], "private")
        with self.assertRaises(ValueError):
            dex_archive.observation(dict(self.record, ms=-1))

    def test_reuse_and_separation(self):
        args = (
            [self.site],
            {self.sid: {"需复核字段": "是", "资源指纹": self.site.digest}},
            self.profile,
            {self.site.dep["digest"]: self.root},
            self.root,
        )
        keys = dict(jdk=None, work=self.root, sdk=None, keyword="自然")
        with patch.object(linux_probe, "attempt", return_value=self.record) as attempt:
            self.assertFalse(list(linux_probe.task(*args, **keys))[0][1])
            self.assertTrue(list(linux_probe.task(*args, **keys))[0][1])
            self.assertEqual(attempt.call_count, 1)
        d = dict(
            id=self.sid,
            hash=self.site.digest,
            ruleHash="",
            decision="待适配",
            reason="旧结论",
            checkedAt="",
            successAt="",
        )
        history.update(self.root, [], [d])
        item = dict(
            条目ID=self.sid,
            资源指纹=d["hash"],
            包指纹=self.site.dep["digest"],
            入口类="csp_Market",
            分组="原生调用线索",
        )
        history._write(self.root / logic.TABLE, item.keys(), [item])
        self.assertEqual(dex_archive.archive(self.root, "022-dex", [self.record])["added"], 1)
        self.assertEqual(dex_archive.archive(self.root, "022-dex", [self.record])["added"], 0)
        changed = history._read(self.root / history.TABLE)[1][0]
        self.assertEqual(changed, dict(d, checkedAt=self.record["at"]))
        for batch, data in (
            ("023-dex", dict(self.record, hash="e" * 64)),
            ("022-dex", dict(self.record, ms=15)),
        ):
            with self.assertRaises(ValueError):
                dex_archive.archive(self.root, batch, [data])

    def test_package_inspection(self):
        path = self.root / "test.jar"
        with zipfile.ZipFile(path, "w") as arch:
            for name in ("classes.dex", "lib/arm/test.so", "README.txt", "app/Local.kt", "src/Test.java"):
                arch.writestr(name, b"")
        self.assertEqual(
            package_origin.inspect(path), dict(DEX文件=1, 原生库文件=1, 源文件=2, 许可或说明文件=1)
        )


if __name__ == "__main__":
    unittest.main()
