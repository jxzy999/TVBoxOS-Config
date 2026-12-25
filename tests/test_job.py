import argparse
import json
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

from discovery import job


BASE = "https://media.example"
REPO = "example/media"


class PublicationTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name) / "state"
        self.path = Path(temp.name) / "settings.json"
        self.options = dict(repository=REPO, origins=[BASE], upstreams=[BASE + "/duo"],
                            seeds=[BASE + "/sample.mp4"], queries=["nature"], delay=0)
        self.configure()
        self.get = self.stub("discovery.network.Client.get", side_effect=self.fetch)
        self.probe = self.stub("discovery.network.Client.probe", return_value=True)
        self.search = self.stub("discovery.network.search", return_value=["https://new.example/watch"])
        self.remote = self.stub("discovery.job._check_remote")
        self.publish = self.stub("discovery.job.publish", return_value={"changed": True, "commit": "a" * 40})

    def stub(self, target, **options):
        mock = patch(target, **options)
        self.addCleanup(mock.stop)
        return mock.start()

    def configure(self, **updates):
        self.options.update(updates)
        self.path.write_text(json.dumps(self.options))

    @staticmethod
    def fetch(url):
        docs = {
            BASE + "/duo": {"urls": ["./line", "https://other.example/config.json"]},
            BASE + "/line": {"sites": [{"key": "news", "type": 1, "api": "./cms"}]},
            BASE + "/cms": {"list": [{"vod_id": "one"}]},
        }
        return json.dumps(docs[url]).encode(), url, "application/json"

    def execute(self, *flags):
        parser = argparse.ArgumentParser()
        job.arguments(parser)
        args = parser.parse_args(["--config", str(self.path), "--data", str(self.data), *flags])
        return job.run(args)

    def preview(self):
        with ZipFile(self.data / "preview.zip") as archive:
            return {name: archive.read(name) for name in archive.namelist()}

    def test_preview_then_scheduled_job(self):
        result = self.execute()
        self.assertEqual("preview", result["status"])
        self.assertEqual(1, result["candidate_hosts"])
        self.assertEqual({"new.example": 1}, json.loads((self.data / "candidates.json").read_bytes()))
        self.remote.assert_not_called()
        self.publish.assert_not_called()
        files = self.preview()
        main = json.loads(files["config.json"])
        self.assertEqual(BASE + "/cms", main["sites"][0]["api"])
        self.assertEqual(1, result["counts"]["videos"])
        self.assertEqual(1, result["counts"]["lives"])
        self.assertNotIn(b"new.example", b"".join(files.values()))
        result = self.execute("--push")
        self.assertEqual("published", result["status"])
        self.remote.assert_called_once_with(REPO)
        self.assertEqual(files, self.publish.call_args.args[0])
        with self.assertRaises(ValueError):
            self.publish.call_args.kwargs["validate_previous"](b'{"sites":[{},{},{}],"lives":[]}')
        self.publish.return_value["changed"] = False
        self.assertEqual("unchanged", self.execute("--push")["status"])

    def test_offline_inspection_and_explicit_replay(self):
        first = self.execute()
        files = self.preview()
        self.configure(seeds=[BASE + "/extra.mp4"])
        self.execute()
        for mock in (self.get, self.search, self.probe):
            mock.reset_mock()
        last_run = (self.data / "last-run.json").read_bytes()
        self.assertEqual(2, len(self.execute("--history")["versions"]))
        pending = self.execute("--candidates")["pending"]
        self.assertEqual({"review", "config-review"}, {row["status"] for row in pending})
        self.assertEqual(last_run, (self.data / "last-run.json").read_bytes())
        self.execute("--from-version", str(first["version"]), "--push")
        self.assertEqual(files, self.publish.call_args.args[0])
        active = [v["id"] for v in self.execute("--history")["versions"] if v["active"]]
        self.assertEqual([first["version"]], active)
        for mock in (self.get, self.search, self.probe):
            mock.assert_not_called()

    def test_no_push_after_full_upstream_failure_even_with_good_local_history(self):
        self.execute()
        previous = self.preview()
        self.get.side_effect = OSError("offline")
        with self.assertRaisesRegex(ValueError, "上游"):
            self.execute("--push")
        self.assertEqual(previous, self.preview())
        self.assertEqual("failed", json.loads((self.data / "last-run.json").read_bytes())["status"])
        self.publish.assert_not_called()

    def test_current_permissions_apply_to_retained_versions(self):
        self.execute()
        self.configure(origins=[])
        with self.assertRaises(ValueError):
            self.execute("--from-version", "1", "--push", "--allow-shrink")
        self.publish.assert_not_called()

    def test_no_overlap_or_unchecked_publication(self):
        self.data.mkdir()
        with closing(sqlite3.connect(self.data / "job.lock.sqlite3")) as db:
            db.execute("BEGIN IMMEDIATE")
            with self.assertRaisesRegex(ValueError, "锁定"):
                self.execute("--push")
        for option in ("--history", "--candidates"):
            with self.assertRaises(ValueError):
                self.execute(option, "--push")
        self.configure(max_checks=0)
        with self.assertRaisesRegex(ValueError, "max_checks"):
            self.execute("--push")
        self.get.assert_not_called()
        self.publish.assert_not_called()


class DestinationTest(unittest.TestCase):
    def test_destination_is_exact_and_never_echoes_git_url(self):
        with patch("discovery.job.subprocess.check_output") as output:
            for url in ("https://github.com/example/media.git", "git@github.com:example/media"):
                output.return_value = url + "\n"
                job._check_remote(REPO)
            for url in ("https://github.com/example/other", "https://private@github.com/example/media",
                        "git@github.com:example/media\ngit@github.com:example/other"):
                output.return_value = url + "\n"
                with self.assertRaises(ValueError) as exc:
                    job._check_remote(REPO)
                self.assertNotIn(url, str(exc.exception))
